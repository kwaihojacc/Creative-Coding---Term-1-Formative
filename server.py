from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, unquote
from mimetypes import guess_type
import csv, json, re, io, uuid, threading, base64
from urllib.parse import parse_qs

import numpy as np
import torch
from PIL import Image, ImageFilter
from transformers import CLIPModel, CLIPProcessor

ROOT = Path(__file__).resolve().parent
PHOTOS_DIR = Path(r'C:\Users\gwh-J\OneDrive - University College London\Documents\Coding\week 1\Web scrapping assignment\Prix_Ars_Electronica\Photos')
CHECKPOINT_DIR = Path(r'C:\Users\gwh-J\OneDrive - University College London\Documents\Coding\week 2\workshop2_data\checkpoints\clip-vit-base-patch32')
CACHE_FILE = ROOT / 'clip_image_embeddings.npy'
INFO_FILE = ROOT / 'clip_image_index.json'
ARTWORK_CSV = PHOTOS_DIR.parent / 'interactive_art_winners.csv'
PORT = 8765
SAM_CHECKPOINT = Path(r'C:\Users\gwh-J\OneDrive - University College London\Documents\Coding\week 2\workshop2_data\checkpoints\sam_b.pt')
SAM_MODEL = None
SAM_LOCK = threading.Lock()
SEGMENT_CACHE = {}
SEGMENT_CACHE_LOCK = threading.Lock()
TD_STATE = {'enabled': False, 'pieces': [], 'particle_color': '#8be7e8',
            'music': {'playing': False, 'bpm': 92, 'bar': 0, 'step': 0}}
TD_STATE_LOCK = threading.Lock()


def image_items():
    rows = []
    for path in sorted(PHOTOS_DIR.iterdir()):
        if not path.is_file() or path.suffix.lower() not in {'.png', '.jpg', '.jpeg', '.webp'}:
            continue
        match = re.match(r'^(\d{4})_\d+_(.*)$', path.stem)
        year, title = (match.group(1), match.group(2)) if match else ('', path.stem)
        title = re.sub(r'_\d+$', '', title).replace('_', ' ').replace('-', ' ').strip()
        rows.append({'file': path.name, 'title': title, 'year': year})
    return rows


def signature(rows):
    return [{'file': row['file'], 'size': (PHOTOS_DIR / row['file']).stat().st_size,
             'mtime_ns': (PHOTOS_DIR / row['file']).stat().st_mtime_ns} for row in rows]


def normalize_title(value):
    return re.sub(r'[^a-z0-9]+', '', value.casefold())


def load_artwork_metadata():
    if not ARTWORK_CSV.exists():
        print(f'Artwork CSV not found: {ARTWORK_CSV}')
        return {}
    with ARTWORK_CSV.open(encoding='utf-8-sig', newline='') as source:
        records = list(csv.DictReader(source))
    by_year = {}
    for record in records:
        by_year.setdefault(str(record.get('Year', '')).strip(), []).append(record)
    result = {}
    for image in PHOTOS_DIR.iterdir():
        if not image.is_file():
            continue
        match = re.match(r'^(\d{4})_\d+_(.+)_\d+$', image.stem)
        if not match:
            continue
        year, slug = match.groups()
        slug_key = normalize_title(slug)
        candidates = by_year.get(year, [])
        exact = [row for row in candidates if normalize_title(row.get('Title', '')) == slug_key]
        if not exact:
            exact = [row for row in candidates if normalize_title(row.get('Title', '')).startswith(slug_key)]
        if not exact:
            continue
        record = max(exact, key=lambda row: len(row.get('Title', '')))
        result[image.name] = {
            'title': record.get('Title', '').strip(),
            'artist': record.get('Artist', '').strip(),
            'year': record.get('Year', '').strip(),
            'description': record.get('Description', '').strip(),
        }
    return result


ARTWORK_METADATA = load_artwork_metadata()



def segment_archive_photo(filename):
    global SAM_MODEL
    safe_name = Path(filename).name
    photo_path = (PHOTOS_DIR / safe_name).resolve()
    if photo_path.parent != PHOTOS_DIR.resolve() or not photo_path.is_file():
        raise FileNotFoundError('That archive photo could not be found.')
    if not SAM_CHECKPOINT.is_file():
        raise FileNotFoundError(f'Segment Anything checkpoint not found: {SAM_CHECKPOINT}')

    # The model is loaded only when the user opens object extraction.
    from ultralytics import SAM
    with SAM_LOCK:
        if SAM_MODEL is None:
            SAM_MODEL = SAM(str(SAM_CHECKPOINT))
        results = SAM_MODEL.predict(str(photo_path), imgsz=1024, verbose=False)

    result = results[0]
    if result.masks is None:
        return {'token': uuid.uuid4().hex, 'width': 0, 'height': 0, 'segments': []}
    with Image.open(photo_path) as source:
        original = source.convert('RGB')
    width, height = original.size
    mask_stack = result.masks.data.detach().cpu().numpy()
    candidates = []
    for mask in mask_stack:
        binary = mask.astype(np.uint8)
        if binary.shape != (height, width):
            mask_image = Image.fromarray(binary * 255).resize((width, height), Image.Resampling.NEAREST)
            binary = (np.asarray(mask_image) > 0).astype(np.uint8)
        area = int(binary.sum())
        fraction = area / max(1, width * height)
        if fraction < 0.002 or fraction > 0.98:
            continue
        ys, xs = np.nonzero(binary)
        if not len(xs):
            continue
        x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        mask_crop = Image.fromarray(binary[y1:y2, x1:x2] * 255, mode='L')
        mask_buffer = io.BytesIO()
        mask_crop.save(mask_buffer, format='PNG', optimize=True)
        rgba = original.crop((x1, y1, x2, y2)).convert('RGBA')
        rgba.putalpha(mask_crop)
        rgba.thumbnail((150, 150), Image.Resampling.LANCZOS)
        preview_buffer = io.BytesIO()
        rgba.save(preview_buffer, format='PNG', optimize=True)
        candidates.append({
            'bbox': [x1, y1, x2 - x1, y2 - y1],
            'mask': mask_buffer.getvalue(),
            'area': fraction,
            'preview': base64.b64encode(preview_buffer.getvalue()).decode('ascii'),
        })
    candidates.sort(key=lambda item: item['area'], reverse=True)
    candidates = candidates[:80]
    token = uuid.uuid4().hex
    with SEGMENT_CACHE_LOCK:
        SEGMENT_CACHE[token] = {'file': safe_name, 'width': width, 'height': height, 'segments': candidates}
        while len(SEGMENT_CACHE) > 4:
            SEGMENT_CACHE.pop(next(iter(SEGMENT_CACHE)))
    public_segments = [
        {'bbox': item['bbox'], 'area': round(item['area'], 4), 'preview': item['preview']}
        for item in candidates
    ]
    return {'token': token, 'width': width, 'height': height, 'segments': public_segments}


def make_archive_cutout(token, index):
    with SEGMENT_CACHE_LOCK:
        entry = SEGMENT_CACHE.get(token)
        if entry is None or index < 0 or index >= len(entry['segments']):
            raise KeyError('This object selection has expired. Run object detection again.')
        photo_name = entry['file']
        segment = entry['segments'][index]
    x, y, width, height = segment['bbox']
    mask = Image.open(io.BytesIO(segment['mask'])).convert('L')
    photo_path = PHOTOS_DIR / photo_name
    with Image.open(photo_path) as source:
        cutout = source.convert('RGBA').crop((x, y, x + width, y + height))
    # A sub-pixel soft edge reduces jagged edges on the printed cutout.
    cutout.putalpha(mask.filter(ImageFilter.GaussianBlur(radius=0.55)))
    output = io.BytesIO()
    cutout.save(output, format='PNG', optimize=True)
    return output.getvalue()


def output_features(output):
    features = output.pooler_output if hasattr(output, 'pooler_output') else output
    return features / features.norm(dim=-1, keepdim=True)


class ClipSearch:
    def __init__(self):
        self.device = 'cuda' if torch.cuda.is_available() else 'cpu'
        self.model = CLIPModel.from_pretrained(CHECKPOINT_DIR, local_files_only=True).to(self.device).eval()
        self.processor = CLIPProcessor.from_pretrained(CHECKPOINT_DIR, local_files_only=True)
        self.items = image_items()
        current_signature = signature(self.items)
        cached = False
        if CACHE_FILE.exists() and INFO_FILE.exists():
            try:
                info = json.loads(INFO_FILE.read_text(encoding='utf-8'))
                matrix = np.load(CACHE_FILE)
                if info.get('signature') == current_signature and matrix.shape[0] == len(info['items']):
                    self.items = info['items']
                    self.embeddings = matrix.astype(np.float32, copy=False)
                    cached = True
            except Exception:
                cached = False
        if not cached:
            self.items, self.embeddings = self.build_index(self.items)
            np.save(CACHE_FILE, self.embeddings)
            INFO_FILE.write_text(json.dumps({'signature': signature(self.items), 'items': self.items}, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'CLIP ready: {len(self.items)} photos | {self.device} | image index {"reused" if cached else "created"}')

    def build_index(self, rows):
        good_items, batches = [], []
        batch_size = 8 if self.device == 'cuda' else 4
        with torch.inference_mode():
            for start in range(0, len(rows), batch_size):
                batch_rows, batch_images = [], []
                for row in rows[start:start + batch_size]:
                    try:
                        with Image.open(PHOTOS_DIR / row['file']) as source:
                            batch_images.append(source.convert('RGB'))
                            batch_rows.append(row)
                    except Exception as exc:
                        print(f'Skipping unreadable image {row["file"]}: {exc}')
                if not batch_images:
                    continue
                inputs = self.processor(images=batch_images, return_tensors='pt')
                inputs = {key: value.to(self.device) for key, value in inputs.items()}
                features = output_features(self.model.get_image_features(**inputs))
                batches.append(features.cpu().float().numpy())
                good_items.extend(batch_rows)
                done = min(start + batch_size, len(rows))
                print(f'Indexed {done}/{len(rows)} photos')
        if not batches:
            raise RuntimeError('No readable photos found. Check the Photos folder path.')
        return good_items, np.vstack(batches)

    def search(self, query, top_k=120):
        inputs = self.processor(text=[query], return_tensors='pt', padding=True)
        inputs = {key: value.to(self.device) for key, value in inputs.items()}
        with torch.inference_mode():
            query_feature = output_features(self.model.get_text_features(**inputs)).cpu().float().numpy()[0]
        scores = self.embeddings @ query_feature
        order = np.argsort(scores)[::-1][:max(1, min(int(top_k), len(scores)))]
        return [{**self.items[int(i)], 'score': float(scores[int(i)])} for i in order]


print('Loading the Workshop 2 CLIP checkpoint…')
SEARCH = ClipSearch()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == '/api/td-state':
            with TD_STATE_LOCK:
                payload = json.dumps(TD_STATE, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(payload)
            return
        if parsed.path.startswith('/Photos/'):
            filename = Path(unquote(parsed.path[len('/Photos/'):])).name
            candidate = (PHOTOS_DIR / filename).resolve()
            if candidate.parent != PHOTOS_DIR.resolve() or not candidate.is_file():
                self.send_error(404)
                return
            mime = guess_type(candidate.name)[0] or 'application/octet-stream'
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(candidate.stat().st_size))
            self.send_header('Cache-Control', 'public, max-age=3600')
            self.end_headers()
            with candidate.open('rb') as f:
                self.wfile.write(f.read())
            return
        if parsed.path == '/api/status':
            payload = json.dumps({'ready': True, 'count': len(SEARCH.items), 'device': SEARCH.device}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if parsed.path == '/api/metadata':
            filename = Path(parse_qs(parsed.query).get('file', [''])[0]).name
            metadata = ARTWORK_METADATA.get(filename)
            if metadata is None:
                payload = json.dumps({'error': 'No artwork record matched this photo.'}).encode('utf-8')
                self.send_response(404)
            else:
                payload = json.dumps(metadata, ensure_ascii=False).encode('utf-8')
                self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        return super().do_GET()

    def do_POST(self):
        route = urlparse(self.path).path
        try:
            length = int(self.headers.get('Content-Length', '0'))
            data = json.loads(self.rfile.read(length))
            if route == '/api/td-state':
                if not isinstance(data, dict) or not isinstance(data.get('pieces', []), list):
                    raise ValueError('TouchDesigner state must contain a list of cutouts.')
                data['pieces'] = data.get('pieces', [])[:120]
                with TD_STATE_LOCK:
                    TD_STATE.clear()
                    TD_STATE.update(data)
                payload = b'{"ok":true}'
                content_type = 'application/json; charset=utf-8'
            elif route == '/api/segment':
                payload = json.dumps(segment_archive_photo(data.get('file', '')), ensure_ascii=False).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            elif route == '/api/cutout':
                payload = make_archive_cutout(str(data.get('token', '')), int(data.get('index', -1)))
                content_type = 'image/png'
            elif route == '/api/search':
                query = str(data.get('query', '')).strip()[:300]
                result = SEARCH.search(query, data.get('top_k', 120)) if query else []
                payload = json.dumps({'results': result}, ensure_ascii=False).encode('utf-8')
                content_type = 'application/json; charset=utf-8'

            else:
                self.send_error(404)
                return
            self.send_response(200)
        except (FileNotFoundError, KeyError, ValueError) as exc:
            payload = json.dumps({'error': str(exc)}, ensure_ascii=False).encode('utf-8')
            content_type = 'application/json; charset=utf-8'
            self.send_response(404 if isinstance(exc, (FileNotFoundError, KeyError)) else 400)
        except Exception as exc:
            payload = json.dumps({'error': str(exc)}, ensure_ascii=False).encode('utf-8')
            content_type = 'application/json; charset=utf-8'
            self.send_response(500)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        print('[web]', fmt % args)


if __name__ == '__main__':
    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    print(f'Open http://127.0.0.1:{PORT} in your browser. Keep this window open while using the gallery. Press Ctrl+C to stop.')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nGallery stopped.')
