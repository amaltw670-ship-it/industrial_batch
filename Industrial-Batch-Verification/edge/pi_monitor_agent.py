import argparse
import base64
import getpass
import os
import threading
import time
import uuid

import cv2
import requests
import adaptive_offloading as app



parser = argparse.ArgumentParser()
parser.add_argument('--interval', type=float, default=2.0)
args = parser.parse_args()
if args.interval < 0:
    parser.error('Invalid interval')

token = os.environ.get('MONITOR_DEVICE_TOKEN') or getpass.getpass('Device token: ')
url = app.CLOUD_URL.rstrip('/') + '/monitor/device/update'
lock = threading.Lock()
stop = threading.Event()
latest = {'frame': None, 'capture_ms': 0, 'frame_time': 0, 'result': {}, 'inspected': None}
settings = {'expected': 1, 'mode': 'adaptive', 'paused': True}
app.LOG_FILE = app.Path(__file__).with_name('cloud_monitor_results.csv')



def jpeg(frame):
    if frame is None:
        return None
    ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
    return base64.b64encode(encoded.tobytes()).decode('ascii') if ok else None


def publish():
    with requests.Session() as session:
        while not stop.is_set():
            try:
                with lock:
                    frame = latest['frame']
                    result = latest['result']
                    inspected = latest['inspected']
                    age = time.monotonic() - latest['frame_time'] if frame is not None else None
                response = session.post(url, headers={'Authorization': 'Bearer '+token}, json={
                    'frame': jpeg(frame), 'result': result, 'inspected': inspected, 'camera_age_s': age
                }, timeout=(3, 5))
                response.raise_for_status()
                config = response.json()
                with lock:
                    settings.update(config)
            except Exception as exc:
                print('Dashboard upload failed:', exc, flush=True)
            stop.wait(1)





def verify():
    system = app.AdaptiveOffloading()
    try:
        while not stop.is_set():
            with lock:
                frame = latest['frame']
                capture_ms = latest['capture_ms']
                age = time.monotonic() - latest['frame_time']
                config = settings.copy()
            if frame is None or age > 3 or config['paused']:
                stop.wait(.2)
                continue
            batch_id = str(uuid.uuid4())
            try:
                result = system.verify(frame.copy(), int(config['expected']), 'station-01', batch_id, capture_ms, mode=config['mode'])
            except Exception as exc:
                result = {'batch_id': batch_id, 'expected_count': config['expected'], 'decision': 'ERROR', 'reason': str(exc)}
            inspected = jpeg(frame)
            with lock:
                latest['result'] = result
                latest['inspected'] = inspected
            print(result.get('decision'), result.get('route'), result.get('detected_count'), flush=True)
            stop.wait(args.interval)
    finally:
        system.http.close()


camera = cv2.VideoCapture(0, cv2.CAP_V4L2)
if not camera.isOpened():
    camera.release()
    raise RuntimeError('Camera unavailable; stop other camera programs first')
camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
threads = [threading.Thread(target=publish, daemon=True), threading.Thread(target=verify, daemon=True)]
for worker in threads:
    worker.start()
print('Cloud monitor agent running. Press Ctrl+C to stop.', flush=True)
try:
    while True:
        start = time.perf_counter()
        ok, frame = camera.read()
        elapsed = (time.perf_counter()-start)*1000
        if ok:
            with lock:
                latest.update(frame=frame, capture_ms=elapsed, frame_time=time.monotonic())
        else:
            time.sleep(.1)
except KeyboardInterrupt:
    pass
finally:
    stop.set()
    camera.release()
    for worker in threads:
        worker.join(timeout=12)
