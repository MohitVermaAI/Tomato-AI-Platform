from fastapi.responses import JSONResponse


def error(status: int, message: str, kind: str, code: str | None = None, headers=None):
    """Error response in the OpenAI format."""
    body = {"error": {"message": message, "type": kind, "code": code}}
    return JSONResponse(body, status_code=status, headers=headers)
