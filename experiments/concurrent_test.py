import argparse
import csv
import os
import getpass
import statistics
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

ROUNDS = 30
STATIONS = [('station-01', 2), ('station-02', 3), ('station-03', 2)]
OUT = Path(__file__).resolve().parent / ('concurrent_results_' + datetime.now().strftime('%Y%m%d_%H%M%S'))

def write_csv(path, rows):
    with path.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

def main():
    parser = argparse.ArgumentParser(description="Concurrent inference experiment on an authorized test system.")
    parser.add_argument("image", type=Path, help="Local JPEG showing exactly two bottles")
    args = parser.parse_args()
    url = os.environ.get("CLOUD_URL", "").rstrip("/")
    endpoint = urlsplit(url)
    if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username
            or endpoint.password or endpoint.query or endpoint.fragment
            or endpoint.path):
        parser.error("Set CLOUD_URL to an HTTPS origin without credentials or a path")
    image = args.image.read_bytes()
    if not image.startswith(b'\xff\xd8') or len(image) > 5 * 1024 * 1024:
        parser.error("Select a JPEG no larger than 5 MiB")
    OUT.mkdir(parents=True, exist_ok=False)
    image_path = OUT / 'concurrent_test_image.jpg'
    image_path.write_bytes(image)
    print('Saved image:', image_path)
    print('Open the saved image and verify that exactly TWO bottles are visible.')
    if input('Confirm two bottles and start 30 rounds? [y/N]: ').strip().lower() != 'y':
        print('Cancelled; no concurrent inference requests sent.')
        return

    token = getpass.getpass('Inference Token: ').strip()
    if not token:
        raise ValueError('An inference token is required')
    headers = {'Authorization': 'Bearer ' + token}
    health = requests.get(url + '/health', headers=headers, timeout=15, allow_redirects=False)
    health.raise_for_status()
    if health.status_code != 200:
        raise RuntimeError('Unexpected health response status')
    print('Cloud health:', health.json())

    def inspect(round_id, station, expected, barrier):
        batch_id = str(uuid.uuid4())
        row = dict(round=round_id, station=station, batch_id=batch_id, actual_count=2,
                   expected_count=expected, expected_decision='PASS' if expected == 2 else 'FAIL',
                   detected_count=None, decision=None, server_id=None, confidence=None,
                   inference_ms=None, server_processing_ms=None, rtt_ms=None, http_status=None,
                   valid_response=False, within_7000ms=False, correct=False, error='')
        start = None
        try:
            barrier.wait(timeout=10)
            start = time.perf_counter()
            r = requests.post(url + '/verify', headers=headers,
                files={'file': ('batch.jpg', image, 'image/jpeg')},
                data={'station_id': station, 'expected_count': expected, 'batch_id': batch_id}, timeout=20, allow_redirects=False)
            elapsed = (time.perf_counter() - start) * 1000
            row.update(http_status=r.status_code, rtt_ms=round(elapsed, 2))
            r.raise_for_status()
            d = r.json()
            valid = (r.status_code == 200 and d['station_id'] == station and d['batch_id'] == batch_id and
                     d['expected_count'] == expected and type(d['detected_count']) is int and
                     d['status'] in ('PASS', 'FAIL'))
            row.update(detected_count=d['detected_count'], decision=d['status'], server_id=d['server_id'],
                       confidence=d.get('mean_confidence'), inference_ms=d.get('inference_ms'),
                       server_processing_ms=d.get('server_processing_ms'), valid_response=valid,
                       within_7000ms=valid and elapsed <= 7000,
                       correct=valid and d['detected_count'] == 2 and d['status'] == row['expected_decision'])
            if not valid:
                row['error'] = 'Invalid or mismatched response'
        except Exception as exc:
            if row['rtt_ms'] is None and start is not None:
                row['rtt_ms'] = round((time.perf_counter() - start) * 1000, 2)
            row['error'] = type(exc).__name__
        return row

    all_rows, round_rows = [], []
    for i in range(1, ROUNDS + 1):
        barrier = threading.Barrier(3)
        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(inspect, i, station, expected, barrier) for station, expected in STATIONS]
            rows = [f.result() for f in futures]
        elapsed = (time.perf_counter() - start) * 1000
        good = [r for r in rows if r['valid_response']]
        all_rows.extend(rows)
        round_rows.append(dict(round=i, vm1_requests=sum(r['server_id']=='vm1' for r in good),
            vm2_requests=sum(r['server_id']=='vm2' for r in good), successful_requests=len(good),
            correct_results=sum(r['correct'] for r in rows),
            mean_rtt_ms=round(statistics.mean(r['rtt_ms'] for r in good),2) if good else None,
            concurrent_elapsed_ms=round(elapsed,2)))
        write_csv(OUT / 'concurrent_requests.csv', all_rows)
        write_csv(OUT / 'concurrent_rounds.csv', round_rows)
        print(f'\nROUND {i}/{ROUNDS} | elapsed {elapsed:.2f} ms', flush=True)
        for r in rows:
            print(r['station'], 'HTTP:', r['http_status'], 'Detected:', r['detected_count'],
                  'Decision:', r['decision'], 'Server:', r['server_id'], 'RTT:', r['rtt_ms'],
                  'Correct:', r['correct'], 'Error:', r['error'], flush=True)
        if i < ROUNDS:
            time.sleep(3)
    good = [r for r in all_rows if r['valid_response']]
    latencies = [r['rtt_ms'] for r in good]
    print('\n===== FINAL SUMMARY =====')
    print('Total rounds:', len(round_rows))
    print('Total requests:', len(all_rows))
    print('Valid responses:', len(good))
    print('Correct results:', sum(r['correct'] for r in all_rows))
    print('Valid responses within 7000 ms RTT:', sum(r['within_7000ms'] for r in all_rows))
    print('HTTP status distribution:', dict(Counter(r['http_status'] for r in all_rows)))
    print('Backend distribution:', dict(Counter(r['server_id'] for r in good)))
    print('Decision distribution:', dict(Counter(r['decision'] for r in good)))
    if latencies:
        print('Mean RTT:', round(statistics.mean(latencies), 2))
        print('Median RTT:', round(statistics.median(latencies), 2))
        print('Min / max RTT:', min(latencies), max(latencies))
    if len(latencies) > 1:
        print('SD RTT:', round(statistics.stdev(latencies), 2))
        print('P95 RTT:', round(statistics.quantiles(latencies, n=100, method='inclusive')[94], 2))
    print('Results saved in:', OUT)

if __name__ == '__main__':
    main()
