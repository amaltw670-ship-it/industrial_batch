import os
import time
import uuid
import threading

import cv2
import numpy as np
import torch

from fastapi import FastAPI, File, Form, UploadFile, HTTPException
from ultralytics import YOLO

app = FastAPI(title="Industrial Batch Verification API")

SERVER_ID = os.environ["SERVER_ID"]
MODEL_NAME = "yolo11m.pt"
MAX_SIZE = 5 * 1024 * 1024

torch.set_num_threads(2)

model = YOLO(MODEL_NAME)
model_lock = threading.Lock()

PRODUCT_CLASS = "bottle"

PRODUCT_CLASS_ID = next(
    k for k, v in model.names.items()
    if v == PRODUCT_CLASS
)


@app.get("/")
def root():
    return {
        "application": "Industrial Batch Verification",
        "server_id": SERVER_ID,
        "model": MODEL_NAME,
        "processing": "cloud"
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "server_id": SERVER_ID,
        "model_loaded": True
    }


@app.post("/verify")
def verify(
    file: UploadFile = File(...),
    expected_count: int = Form(..., ge=1, le=100),
    station_id: str = Form("station-01"),
    batch_id: str = Form("batch-01")
):
    start = time.perf_counter()

    contents = file.file.read(MAX_SIZE + 1)

    if len(contents) > MAX_SIZE:
        raise HTTPException(413, "Image exceeds 5 MB")

    if not contents:
        raise HTTPException(400, "Empty image")

    try:
        image = cv2.imdecode(
            np.frombuffer(contents, dtype=np.uint8),
            cv2.IMREAD_COLOR
        )
    except cv2.error:
        raise HTTPException(400, "Invalid image")

    if image is None:
        raise HTTPException(400, "Invalid image")

    with model_lock:
        inference_start = time.perf_counter()

        result = model.predict(
            source=image,
            imgsz=640,
            conf=0.25,
            classes=[PRODUCT_CLASS_ID],
            device="cpu",
            verbose=False
        )[0]

        inference_ms = (
            time.perf_counter() - inference_start
        ) * 1000

    detected_count = len(result.boxes)

    confidences = (
        result.boxes.conf.cpu().tolist()
        if detected_count > 0 else []
    )

    mean_confidence = (
        sum(confidences) / len(confidences)
        if confidences else None
    )

    status = (
        "PASS"
        if detected_count == expected_count
        else "FAIL"
    )

    return {
        "request_id": str(uuid.uuid4()),
        "station_id": station_id,
        "batch_id": batch_id,
        "server_id": SERVER_ID,
        "processing": "cloud",
        "model": MODEL_NAME,
        "product_class": PRODUCT_CLASS,
        "expected_count": expected_count,
        "detected_count": detected_count,
        "missing_count": max(
            expected_count - detected_count, 0
        ),
        "extra_count": max(
            detected_count - expected_count, 0
        ),
        "status": status,
        "mean_confidence": (
            round(mean_confidence, 4)
            if mean_confidence is not None else None
        ),
        "inference_ms": round(inference_ms, 2),
        "server_processing_ms": round(
            (time.perf_counter() - start) * 1000, 2
        )
    }
