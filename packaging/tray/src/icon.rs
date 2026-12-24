//! The tray icon, drawn from the app icon so the two can't drift apart.

use ksni::Icon;

const SVG: &str = include_str!("../../exl3-companion.svg");
const SIZES: [usize; 4] = [22, 32, 48, 64];
/// Samples per pixel in each direction, for smooth edges
const SAMPLES: usize = 4;

struct Rect {
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    r: f32,
    rgb: [u8; 3],
}

impl Rect {
    fn contains(&self, px: f32, py: f32) -> bool {
        // Distance from the rectangle that the corners are rounded around
        let dx = (self.x + self.r - px).max(px - (self.x + self.w - self.r)).max(0.0);
        let dy = (self.y + self.r - py).max(py - (self.y + self.h - self.r)).max(0.0);
        dx * dx + dy * dy <= self.r * self.r
    }
}

fn attribute<'a>(tag: &'a str, name: &str) -> &'a str {
    let start = tag.find(&format!(" {name}=\"")).expect("attribute") + name.len() + 3;
    tag[start..].split('"').next().unwrap()
}

/// The <rect> elements, in drawing order. The file has nothing else; the test checks that.
fn rects(svg: &str) -> Vec<Rect> {
    svg.split("<rect")
        .skip(1)
        .filter(|tag| tag.starts_with(" x="))
        .map(|tag| {
            let number = |name| attribute(tag, name).parse().expect("number");
            let fill = attribute(tag, "fill").trim_start_matches('#');
            let color = u32::from_str_radix(fill, 16).expect("#RRGGBB").to_be_bytes();
            Rect {
                x: number("x"),
                y: number("y"),
                w: number("width"),
                h: number("height"),
                r: number("rx"),
                rgb: [color[1], color[2], color[3]],
            }
        })
        .collect()
}

fn draw(rects: &[Rect], size: usize) -> Icon {
    let scale = 64.0 / (size * SAMPLES) as f32;
    let at = |i: usize, sample: usize| ((i * SAMPLES + sample) as f32 + 0.5) * scale;
    let mut data = Vec::with_capacity(size * size * 4);
    for y in 0..size {
        for x in 0..size {
            let mut sum = [0usize; 3];
            let mut covered = 0;
            for sample in 0..SAMPLES * SAMPLES {
                let (px, py) = (at(x, sample % SAMPLES), at(y, sample / SAMPLES));
                if let Some(top) = rects.iter().rev().find(|r| r.contains(px, py)) {
                    covered += 1;
                    for (total, c) in sum.iter_mut().zip(top.rgb) {
                        *total += c as usize;
                    }
                }
            }
            data.push((covered * 255 / (SAMPLES * SAMPLES)) as u8);
            data.extend(sum.map(|total| (total / covered.max(1)) as u8));
        }
    }
    Icon { width: size as i32, height: size as i32, data }
}

pub fn icons() -> Vec<Icon> {
    let rects = rects(SVG);
    SIZES.iter().map(|&size| draw(&rects, size)).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_the_app_icon() {
        assert_eq!(rects(SVG).len(), SVG.matches("\n  <").count() - 1, "an element other than <rect>, besides the comment");
        let icons = icons();
        assert_eq!(icons.len(), SIZES.len());
        for icon in icons {
            let size = icon.width as usize;
            assert_eq!(icon.data.len(), size * size * 4);
            let argb = |x: usize, y: usize| &icon.data[(y * size + x) * 4..][..4];
            assert_eq!(argb(size / 2, size / 2), [0xff, 0xff, 0x8a, 0x4c], "orange core");
            assert_eq!(argb(size * 17 / 64, size / 2), [0xff, 0x10, 0x13, 0x17], "dark chip");
            assert_eq!(argb(0, 0)[0], 0, "transparent corner");
        }
    }
}
