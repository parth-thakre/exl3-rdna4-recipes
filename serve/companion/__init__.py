"""EXL3 Companion: the local GUI's backend. serve/controller.py is the entry point."""

MODEL_ALIAS = "exl3-local"
CONTAINER = "exl3-rdna4"  # container/run.sh owns this name
LABEL = "io.exl3.companion"  # on containers that EXL3 Companion may change; f"{LABEL}.job" names the task that started one


class ApiError(Exception):
    """An error the GUI shows: {"error": {"code", "message", "action", ...}}."""

    STATUS = {
        "bad_request": 400,
        "token_required": 401,
        "forbidden_origin": 403,
        "not_found": 404,
        "busy": 409,
        "needs_confirm": 409,
        "conflict": 409,
        "internal": 500,
        "unavailable": 503,
    }

    def __init__(self, code: str, message: str, label: str | None = None, command: str | None = None, **extra) -> None:
        super().__init__(message)
        self.code = code
        self.status = self.STATUS[code]
        action = {"label": label, "command": command} if label else None
        self.body = {"error": {"code": code, "message": message, "action": action, **extra}}
