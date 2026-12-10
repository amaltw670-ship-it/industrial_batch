import os
import hashlib
import secrets
import time
import threading
from collections import deque

from fastapi import FastAPI, Request, HTTPException

app = FastAPI(
    docs_url=None,
    redoc_url=None,
    openapi_url=None
)

TOKEN_HASH = os.environ["TOKEN_HASH"]

MAX_REQUESTS = 120
WINDOW_SECONDS = 60

requests_history = deque()
lock = threading.Lock()


@app.get("/auth")
def authenticate(request: Request):

    supplied = request.headers.get("authorization", "")

    if not supplied.startswith("Bearer "):
        raise HTTPException(
            401, "Bearer token required",
            headers={"WWW-Authenticate": "Bearer"}
        )

    token = supplied[7:]
    supplied_hash = hashlib.sha256(token.encode()).hexdigest()

    if not secrets.compare_digest(supplied_hash, TOKEN_HASH):
        raise HTTPException(
            401, "Invalid token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    with lock:
        now = time.monotonic()

        while requests_history and now - requests_history[0] >= WINDOW_SECONDS:
            requests_history.popleft()

        if len(requests_history) >= MAX_REQUESTS:
            raise HTTPException(
                429,
                "Rate limit exceeded",
                headers={"Retry-After": "60"}
            )

        requests_history.append(now)

    return {"authorized": True}
