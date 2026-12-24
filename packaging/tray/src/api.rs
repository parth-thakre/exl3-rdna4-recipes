//! A small HTTP client for the EXL3 Companion service. It only ever connects to 127.0.0.1.

use serde_json::{Value, json};
use std::fmt;
use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, TcpStream};
use std::os::unix::fs::MetadataExt;
use std::path::PathBuf;
use std::time::Duration;

const MAX_ANSWER: u64 = 4 << 20;
/// What a connection to 127.0.0.1 can reach, as /proc/net/tcp and tcp6 write it: 127.0.0.1, 0.0.0.0, ::ffff:127.0.0.1,
/// :: and ::1
const LOCAL_ADDRESSES: [&str; 5] = [
    "0100007F",
    "00000000",
    "0000000000000000FFFF00000100007F",
    "00000000000000000000000000000000",
    "00000000000000000000000001000000",
];

/// Safe in a header and a URL
fn is_token(text: &str) -> bool {
    !text.is_empty() && text.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

/// Whether this user runs what listens on the port. Anyone on this computer can while the service doesn't, and our token
/// mustn't go to them.
fn port_is_ours(port: u16) -> bool {
    let Ok(me) = std::fs::metadata("/proc/self") else { return false };
    let tables = ["/proc/net/tcp", "/proc/net/tcp6"].map(|t| std::fs::read_to_string(t).unwrap_or_default());
    only_owner(&tables.concat(), port, me.uid())
}

/// Whether there is a listener on the port, and none of another user.
fn only_owner(tables: &str, port: u16, user: u32) -> bool {
    let owner = |line: &str| -> Option<u32> {
        let fields: Vec<&str> = line.split_whitespace().collect();
        let (address, number) = fields.get(1)?.split_once(':')?;
        let here = *fields.get(3)? == "0A" && u16::from_str_radix(number, 16) == Ok(port) && LOCAL_ADDRESSES.contains(&address);
        if here { fields.get(7)?.parse().ok() } else { None }
    };
    let owners: Vec<u32> = tables.lines().filter_map(owner).collect();
    !owners.is_empty() && owners.iter().all(|&o| o == user)
}

#[derive(Debug)]
pub enum Error {
    /// The service isn't there, or isn't answering
    Offline(String),
    /// It answered with an error: the code and the message for the user
    Refused(String, String),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        match self {
            Error::Offline(why) => write!(f, "EXL3 Companion isn't answering: {why}"),
            Error::Refused(_, message) => f.write_str(message),
        }
    }
}

impl From<io::Error> for Error {
    fn from(e: io::Error) -> Self {
        Error::Offline(e.to_string())
    }
}

pub struct Api {
    pub port: u16,
    pub state_dir: PathBuf,
}

impl Api {
    /// The page's address with a code that lets it make changes. It works once, within 30 seconds: the address ends up in
    /// the browser's command line, where every user of this computer can read it. Without a code the page is read-only.
    pub fn page(&self) -> String {
        let answer = self.post("/api/system/launch-code", &json!({})).unwrap_or_default();
        match answer["code"].as_str().filter(|code| is_token(code)) {
            Some(code) => format!("http://127.0.0.1:{}/#c={code}", self.port),
            None => format!("http://127.0.0.1:{}/", self.port),
        }
    }

    /// Read each time: the service writes a new one if the file is lost.
    fn token(&self) -> Result<String, Error> {
        let path = self.state_dir.join("control.token");
        let token = std::fs::read_to_string(&path).unwrap_or_default().trim().to_string();
        if !is_token(&token) {
            return Err(Error::Offline(format!("can't read {}", path.display())));
        }
        Ok(token)
    }

    pub fn get(&self, path: &str) -> Result<Value, Error> {
        self.send(&format!("GET {path} HTTP/1.1\r\n"), "")
    }

    pub fn post(&self, path: &str, body: &Value) -> Result<Value, Error> {
        if !port_is_ours(self.port) {
            return Err(Error::Offline(format!("port {} isn't used by a program of yours", self.port)));
        }
        let head = format!(
            "POST {path} HTTP/1.1\r\nX-EXL3-Token: {}\r\nContent-Type: application/json\r\n",
            self.token()?
        );
        self.send(&head, &body.to_string())
    }

    fn send(&self, head: &str, body: &str) -> Result<Value, Error> {
        let mut stream = TcpStream::connect((Ipv4Addr::LOCALHOST, self.port))?;
        // /api/apps and starting a model ask the container engine first
        stream.set_read_timeout(Some(Duration::from_secs(30)))?;
        stream.set_write_timeout(Some(Duration::from_secs(5)))?;
        let rest = format!(
            "Host: 127.0.0.1:{}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            self.port,
            body.len()
        );
        stream.write_all(format!("{head}{rest}").as_bytes())?;
        let mut answer = Vec::new();
        stream.take(MAX_ANSWER).read_to_end(&mut answer)?;
        parse(&answer)
    }
}

/// The service always sends Content-Length and closes the connection, so the body is everything after the headers.
fn parse(answer: &[u8]) -> Result<Value, Error> {
    let bad = || Error::Offline("unexpected answer".into());
    let split = answer.windows(4).position(|w| w == b"\r\n\r\n").ok_or_else(bad)?;
    let head = String::from_utf8_lossy(&answer[..split]);
    let status: u16 = head.split(' ').nth(1).and_then(|s| s.parse().ok()).ok_or_else(bad)?;
    let body: Value = serde_json::from_slice(&answer[split + 4..]).map_err(|_| bad())?;
    if status < 400 {
        return Ok(body);
    }
    let text = |name: &str| body["error"][name].as_str().map(str::to_string);
    Err(Error::Refused(
        text("code").unwrap_or_default(),
        text("message").unwrap_or_else(|| format!("HTTP {status}")),
    ))
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread::{self, JoinHandle};

    /// Answers one request per entry and returns the requests it got.
    pub fn serve(answers: Vec<(u16, Value)>) -> (Api, JoinHandle<Vec<String>>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let state_dir = std::env::temp_dir().join(format!("exl3-tray-test-{}-{port}", std::process::id()));
        std::fs::create_dir_all(&state_dir).unwrap();
        std::fs::write(state_dir.join("control.token"), "test-token_123\n").unwrap();
        let folder = state_dir.clone();
        let server = thread::spawn(move || {
            let mut requests = Vec::new();
            for (status, body) in answers {
                let (mut stream, _) = listener.accept().unwrap();
                let mut request = Vec::new();
                let mut buffer = [0; 4096];
                loop {
                    let n = stream.read(&mut buffer).unwrap();
                    request.extend(&buffer[..n]);
                    let text = String::from_utf8_lossy(&request);
                    let Some((head, sent)) = text.split_once("\r\n\r\n") else { continue };
                    let length: usize = head
                        .lines()
                        .find_map(|l| l.strip_prefix("Content-Length: "))
                        .unwrap()
                        .parse()
                        .unwrap();
                    if sent.len() >= length {
                        break;
                    }
                }
                requests.push(String::from_utf8(request).unwrap());
                let body = body.to_string();
                write!(stream, "HTTP/1.1 {status} X\r\nContent-Length: {}\r\n\r\n{body}", body.len()).unwrap();
            }
            std::fs::remove_dir_all(folder).unwrap();
            requests
        });
        (Api { port, state_dir }, server)
    }

    #[test]
    fn only_changes_carry_the_token() {
        let (api, server) = serve(vec![(200, json!({"apps": []})), (202, json!({"job_id": "a"}))]);
        api.get("/api/apps").unwrap();
        api.post("/api/models/stop", &json!({"confirm": []})).unwrap();
        let requests = server.join().unwrap();
        assert!(requests[0].starts_with("GET /api/apps HTTP/1.1\r\n"));
        assert!(requests[0].contains(&format!("\r\nHost: 127.0.0.1:{}\r\n", api.port)));
        assert!(!requests[0].contains("Token"));
        assert!(requests[1].contains("\r\nX-EXL3-Token: test-token_123\r\n"));
        assert!(requests[1].ends_with("\r\n\r\n{\"confirm\":[]}"));
    }

    #[test]
    fn the_page_gets_a_code_and_never_the_token() {
        let (api, server) = serve(vec![
            (200, json!({"code": "one-time_code"})),
            (200, json!({"code": "x y&z"})),
            (401, json!({"error": {"code": "token_required"}})),
        ]);
        let plain = format!("http://127.0.0.1:{}/", api.port);
        assert_eq!(api.page(), format!("{plain}#c=one-time_code"));
        assert_eq!(api.page(), plain, "not something to put in a URL");
        assert_eq!(api.page(), plain, "read-only");
        assert!(server.join().unwrap()[0].starts_with("POST /api/system/launch-code HTTP/1.1\r\nX-EXL3-Token: test-token_123\r\n"));
    }

    #[test]
    fn who_has_the_port() {
        let row = |address: &str, port: u16, state: &str, uid: u32| {
            format!("   0: {address}:{port:04X} 00000000:0000 {state} 00000000:00000000 00:00000000 00000000  {uid}        0 1 1\n")
        };
        let head = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n";
        let [loopback, any, mapped, any6, loopback6] = LOCAL_ADDRESSES;
        for (tables, ours) in [
            (vec![], false),
            (vec![row(loopback, 8097, "0A", 1000)], true),
            (vec![row(loopback, 8097, "0A", 1001)], false),
            (vec![row(loopback, 8097, "0A", 0)], false),
            (vec![row(loopback, 8097, "01", 1000)], false),
            (vec![row(loopback, 8096, "0A", 1000)], false),
            (vec![row("0501A8C0", 8097, "0A", 1000)], false),
            (vec![row("0501A8C0", 8097, "0A", 1001), row(any, 8097, "0A", 1000)], true),
            (vec![row(any6, 8097, "0A", 1000)], true),
            (vec![row(mapped, 8097, "0A", 1001)], false),
            (vec![row(loopback, 8097, "0A", 1001), row(loopback6, 8097, "0A", 1000)], false),
        ] {
            assert_eq!(only_owner(&(head.to_string() + &tables.concat()), 8097, 1000), ours, "{tables:?}");
        }
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        assert!(port_is_ours(port));
        drop(listener);
        assert!(!port_is_ours(port));
    }

    #[test]
    fn errors() {
        let refusal = json!({"error": {"code": "busy", "message": "Wait"}});
        let (api, server) = serve(vec![(409, refusal)]);
        match api.get("/api/models") {
            Err(Error::Refused(code, message)) => assert_eq!((code.as_str(), message.as_str()), ("busy", "Wait")),
            other => panic!("{other:?}"),
        }
        server.join().unwrap();
        assert!(matches!(api.get("/api/models"), Err(Error::Offline(_))), "nobody is listening any more");
        // The state directory is gone too: no token, no request
        assert!(matches!(api.post("/api/models/stop", &json!({})), Err(Error::Offline(_))));
        assert_eq!(api.page(), format!("http://127.0.0.1:{}/", api.port));
        for broken in ["", "HTTP/1.1 200 OK\r\n\r\n<html>", "nonsense\r\n\r\n{}"] {
            assert!(parse(broken.as_bytes()).is_err());
        }
    }
}
