import http.server
import socketserver
import subprocess
import json
import urllib.parse
import os
import sys
import re
import threading
import datetime
import time
from socketserver import ThreadingMixIn

# --- CONFIG ---
PORT = 8090
BUS = 3

# In-memory cache
PLAYER_CACHE = {} # { id: {is_yt, title, status, length} }
LAST_LIST_UPDATE = 0
YT_CHROME_MIGRATED = False
LAST_TOGGLED_PLAYER = ""
cache_lock = threading.Lock()
i2c_lock = threading.Lock()

def log(msg):
    timestamp = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{timestamp}] {msg}", flush=True)

def shell_log(args):
    timestamp = datetime.datetime.now().strftime("%H:%M:%S")
    msg = f"[{timestamp}]   [SHELL] {' '.join(args)}\n"
    try:
        with open('shell.log', 'a') as f:
            f.write(msg)
    except:
        pass

def clean_media_title(title):
    if not title: return ""
    title = re.sub(r'^\(\d+\+?\)\s*', '', title)
    for s in [' - YouTube', ' | YouTube Music', ' - Brave', ' - Chromium', ' - Firefox']:
        title = title.replace(s, '')
    return title.strip()

def get_output(args, timeout=1, quiet=False):
    if not quiet: shell_log(args)
    try:
        return subprocess.check_output(args, stderr=subprocess.STDOUT, timeout=timeout).decode('utf-8').strip()
    except: return ""

def run_cmd(args, timeout=2, quiet=False):
    if not quiet: shell_log(args)
    try: return subprocess.run(args, stderr=subprocess.DEVNULL, timeout=timeout)
    except: return None

# --- MEDIA LOGIC ---
def get_brave_player():
    out = get_output(['playerctl', '-l'], quiet=True)
    if out:
        for p in out.split('\n'):
            if p.startswith('brave'): return p
    return 'brave'

def update_players_cache(force=False):
    global PLAYER_CACHE, LAST_LIST_UPDATE
    now = time.time()
    if not force and (now - LAST_LIST_UPDATE < 60):
        return [{"id": k, "title": v["title"], "status": v["status"]} for k, v in PLAYER_CACHE.items()]

    log("MEDIA: Full refresh of players list...")
    out = get_output(['playerctl', '-l'])
    players_raw = out.split('\n') if out else []
    new_cache = {}
    
    for p in players_raw:
        if not p or 'plasma' in p or p.startswith('brave'): continue
        title = get_output(['playerctl', '-p', p, 'metadata', 'xesam:title'])
        if not title: continue
        
        status = get_output(['playerctl', '-p', p, 'status'])
        url = get_output(['playerctl', '-p', p, 'metadata', 'xesam:url'])
        
        clean = clean_media_title(title)
        new_cache[p] = {
            # is_yt indicates if it's YouTube Music, which triggers the Brave migration logic
            "is_yt": 'music.youtube.com' in url,
            "title": clean,
            "status": status,
            "length": 0, # Will be filled during the first progress query
            "fixed": False
        }
    
    with cache_lock:
        PLAYER_CACHE = new_cache
        LAST_LIST_UPDATE = now
    return [{"id": k, "title": v["title"], "status": v["status"]} for k, v in PLAYER_CACHE.items()]

def get_player_progress(p_id):
    if not p_id or p_id == "undefined": return {'position': 0, 'length': 0, 'status': 'Stopped'}
    
    # 1. Fetch everything in a single D-Bus call (quiet=True to avoid spamming logs every 2s)
    out = get_output(['playerctl', '-p', p_id, 'metadata', '--format', '{{status}}|{{position}}|{{mpris:length}}'], quiet=True)
    
    status, pos, length = 'Stopped', 0.0, 0.0
    if out:
        parts = out.split('|')
        if len(parts) >= 1 and parts[0]: status = parts[0]
        
        # 2. Position Handling (Chrome.tab uses seconds, others use microseconds)
        if len(parts) >= 2 and parts[1]: 
            try:
                val = float(parts[1])
                # If the value is > 100,000 it's almost certainly microseconds (100k ms = 0.1s)
                # Standard song positions in seconds won't reach these high numbers.
                pos = val / 1000000.0 if val > 100000 else val
            except: pass
            
        # 3. Length Handling
        if len(parts) >= 3 and parts[2]:
            try:
                val = float(parts[2])
                length = val / 1000000.0 if val > 100000 else val
            except: pass

    is_yt = False
    needs_length_fix = False
    with cache_lock:
        if p_id in PLAYER_CACHE:
            is_yt = PLAYER_CACHE[p_id]["is_yt"]
            
            # If length is 0, it's not YouTube Music, and it's a Chrome tab, try the "Double Toggle" trick
            if length == 0 and not is_yt and p_id.startswith('chrome') and not PLAYER_CACHE[p_id].get('fixed'):
                needs_length_fix = True
                PLAYER_CACHE[p_id]['fixed'] = True
            
            if length == 0:
                length = PLAYER_CACHE[p_id]["length"]
            else:
                PLAYER_CACHE[p_id]["length"] = length

    # 4. LENGTH TRICK: Sometimes Chrome (non-YT Music) doesn't expose the track length.
    # By performing a double play-pause, we force a Brave instance to appear,
    # which does report the actual video/audio duration.
    if needs_length_fix:
        log(f"FIX: Forcing migration of {p_id} to Brave to retrieve track duration")
        run_cmd(['playerctl', '-p', p_id, 'play-pause'], quiet=True)
        run_cmd(['playerctl', '-p', p_id, 'play-pause'], quiet=True)
        # Attempt to retrieve duration from the newly created Brave instance
        brave_player = get_brave_player()
        len_out = get_output(['playerctl', '-p', brave_player, 'metadata', '--format', '{{mpris:length}}'], quiet=True)
        try:
            val = float(len_out)
            length = val / 1000000.0 if val > 100000 else val
            with cache_lock:
                if p_id in PLAYER_CACHE: PLAYER_CACHE[p_id]["length"] = length
        except: pass

    # 5. Fix YT Music Status (YouTube Music is "picky" and sometimes fails to report 
    # its status correctly in Chrome, so we use the Brave instance to verify it)
    if is_yt and status == 'Paused':
        brave_player = get_brave_player()
        brave_status = get_output(['playerctl', '-p', brave_player, 'status'], quiet=True)
        if brave_status: status = brave_status

    return {'position': pos, 'length': length, 'status': status}

# --- SERVER ---
class ThreadedHTTPServer(ThreadingMixIn, http.server.HTTPServer): daemon_threads = True

class MonitorHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        log(f"REQ: {args[0]}")

    def do_GET(self):
        url = urllib.parse.urlparse(self.path); path = url.path
        if path == '/api/status':
            res = {
                'brightness': self.get_vcp_cached(0x10), 
                'volume': self.get_system_volume(), 
                'contrast': self.get_vcp_cached(0x12)
            }
            self.send_json(res); return
        elif path == '/api/media/players':
            self.send_json(update_players_cache()); return
        elif path == '/api/media/progress':
            p_id = urllib.parse.parse_qs(url.query).get('player', [None])[0]
            self.send_json(get_player_progress(p_id)); return
        super().do_GET()

    def do_POST(self):
        global YT_CHROME_MIGRATED, LAST_TOGGLED_PLAYER
        url = urllib.parse.urlparse(self.path); path = url.path
        length = int(self.headers.get('Content-Length', 0))
        params = urllib.parse.parse_qs(self.rfile.read(length).decode('utf-8'))
        p_id = params.get('player', [None])[0]
        
        if path == '/api/media/toggle':
            log(f"ACTION: Toggle Play/Pause on {p_id}")
            
            if p_id != LAST_TOGGLED_PLAYER:
                YT_CHROME_MIGRATED = False
                LAST_TOGGLED_PLAYER = p_id

            is_yt = False
            with cache_lock:
                if p_id in PLAYER_CACHE: is_yt = PLAYER_CACHE[p_id]["is_yt"]
            
            # Special logic for YouTube Music: on the first interaction, we force 'play'
            # in Chrome to ensure the Brave MPRIS instance is created and focused.
            if is_yt:
                if p_id == 'chrome':
                    if not YT_CHROME_MIGRATED:
                        run_cmd(['playerctl', '-p', p_id, 'play'])
                        YT_CHROME_MIGRATED = True
                    else:
                        brave_player = get_brave_player()
                        run_cmd(['playerctl', '-p', brave_player, 'play-pause'])
                else:
                    run_cmd(['playerctl', '-p', p_id, 'play'])
                    brave_player = get_brave_player()
                    run_cmd(['playerctl', '-p', brave_player, 'play-pause'])
            else:
                run_cmd(['playerctl', '-p', p_id, 'play-pause'])
            self.send_response(200); self.end_headers(); return
        elif path == '/api/set':
            v, val = params.get('vcp')[0], params.get('value')[0]
            log(f"ACTION: Set VCP {v} to {val}")
            
            if int(v) == 98: # Volume
                self.set_system_volume(val)
            else:
                with i2c_lock: run_cmd(['ddcutil', 'setvcp', hex(int(v)), str(val), '--bus', str(BUS)], timeout=3)
            
            self.send_response(200); self.end_headers(); return
        elif path == '/api/media/seek_abs':
            target_id = p_id
            is_yt = False
            with cache_lock:
                if p_id in PLAYER_CACHE: is_yt = PLAYER_CACHE[p_id]["is_yt"]
            
            # Special logic for YouTube Music: on the first interaction, we force 'play'
            # in Chrome to ensure the Brave MPRIS instance is created and focused.
            if is_yt:
                if p_id != LAST_TOGGLED_PLAYER:
                    YT_CHROME_MIGRATED = False
                    LAST_TOGGLED_PLAYER = p_id
                
                if not YT_CHROME_MIGRATED:
                    if p_id == 'chrome':
                        run_cmd(['playerctl', '-p', p_id, 'play'])
                        run_cmd(['playerctl', '-p', get_brave_player(), 'play-pause'])
                    else:
                        run_cmd(['playerctl', '-p', p_id, 'play'])
                    YT_CHROME_MIGRATED = True
                target_id = get_brave_player()
            
            run_cmd(['playerctl', '-p', target_id, 'position', params.get('seconds')[0]])
            self.send_response(200); self.end_headers(); return
        elif path == '/api/media/seek':
            target_id = p_id
            is_yt = False
            with cache_lock:
                if p_id in PLAYER_CACHE: is_yt = PLAYER_CACHE[p_id]["is_yt"]
            
            # Special logic for YouTube Music: on the first interaction, we force 'play'
            # in Chrome to ensure the Brave MPRIS instance is created and focused.
            if is_yt:
                if p_id != LAST_TOGGLED_PLAYER:
                    YT_CHROME_MIGRATED = False
                    LAST_TOGGLED_PLAYER = p_id
                
                if not YT_CHROME_MIGRATED:
                    if p_id == 'chrome':
                        run_cmd(['playerctl', '-p', p_id, 'play'])
                        run_cmd(['playerctl', '-p', get_brave_player(), 'play-pause'])
                    else:
                        run_cmd(['playerctl', '-p', p_id, 'play'])
                    YT_CHROME_MIGRATED = True
                target_id = get_brave_player()
            
            # playerctl position OFFSET+/-
            direction = params.get('direction')[0]
            seconds = params.get('seconds')[0]
            sign = '+' if direction == 'forward' else '-'
            run_cmd(['playerctl', '-p', target_id, 'position', f'{seconds}{sign}'])
            self.send_response(200); self.end_headers(); return
        elif path == '/api/media/skip':
            target_id = p_id
            is_yt = False
            with cache_lock:
                if p_id in PLAYER_CACHE: is_yt = PLAYER_CACHE[p_id]["is_yt"]
            
            # Special logic for YouTube Music: on the first interaction, we force 'play'
            # in Chrome to ensure the Brave MPRIS instance is created and focused.
            if is_yt:
                if p_id != LAST_TOGGLED_PLAYER:
                    YT_CHROME_MIGRATED = False
                    LAST_TOGGLED_PLAYER = p_id
                
                if not YT_CHROME_MIGRATED:
                    if p_id == 'chrome':
                        run_cmd(['playerctl', '-p', p_id, 'play'])
                        run_cmd(['playerctl', '-p', get_brave_player(), 'play-pause'])
                    else:
                        run_cmd(['playerctl', '-p', p_id, 'play'])
                    YT_CHROME_MIGRATED = True
                target_id = get_brave_player()
                
            run_cmd(['playerctl', '-p', target_id, params.get('direction')[0]])
            self.send_response(200); self.end_headers(); return
        self.send_error(404)

    def send_json(self, data):
        self.send_response(200); self.send_header('Content-type', 'application/json'); self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def get_vcp_cached(self, code):
        # We don't use cache for hardware settings to ensure real-time values, but we use locks for safety
        hex_code = hex(code)
        with i2c_lock:
            res = get_output(['ddcutil', 'getvcp', hex_code, '--bus', str(BUS), '--terse'], timeout=3)
            try: return int(res.split()[3]) if len(res.split()) >= 4 else 0
            except: return 0

    def get_system_volume(self):
        res = get_output(['pactl', 'get-sink-volume', '@DEFAULT_SINK@'], quiet=True)
        # Output format: Volume: front-left: 44563 /  68% / ...
        try:
            match = re.search(r'(\d+)%', res)
            return int(match.group(1)) if match else 0
        except: return 0

    def set_system_volume(self, val):
        run_cmd(['pactl', 'set-sink-volume', '@DEFAULT_SINK@', f'{val}%'], quiet=True)

if __name__ == '__main__':
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s.connect(('10.255.255.255', 1)); IP = s.getsockname()[0]
    except: IP = '127.0.0.1'
    finally: s.close()
    log(f"--- SERVER READY: http://{IP}:{PORT} ---")
    with ThreadedHTTPServer(("", PORT), MonitorHandler) as httpd:
        httpd.serve_forever()
