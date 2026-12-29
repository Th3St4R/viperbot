"""Offline smoke test with real yt-dlp and FFmpeg, no external media."""
import asyncio
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

import bot


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('yt-dlp'), 'media tools missing')
class Media(unittest.IsolatedAsyncioTestCase):
    async def test_video_audio(self):
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            fixture = Path(source, 'sample.mp4')
            await asyncio.to_thread(subprocess.run, [
                'ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=blue:s=320x240',
                '-f', 'lavfi', '-i', 'anullsrc', '-t', '1', '-c:v', 'mpeg4', '-c:a', 'aac',
                str(fixture)], check=True)
            await asyncio.to_thread(subprocess.run, [
                'ffmpeg', '-loglevel', 'error', '-i', str(fixture), '-c:v', 'libx264',
                '-c:a', 'copy', '-f', 'hls', str(Path(source, 'video.m3u8'))], check=True)
            Path(source, 'master.m3u8').write_text(
                '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=200000,RESOLUTION=320x240\nvideo.m3u8\n')
            with ThreadingHTTPServer(('127.0.0.1', 0), partial(Quiet, directory=source)) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    url = f'http://127.0.0.1:{server.server_port}/sample.mp4'
                    info = await bot.extract(url, output)
                    self.assertIn('mp3', bot.options(info))
                    mp3 = await bot.extract(url, output, 'mp3')
                    self.assertGreater(mp3.stat().st_size, 0)
                    mp3.unlink()
                    video = url.replace('sample.mp4', 'master.m3u8')
                    self.assertIn('240', bot.options(await bot.extract(video, output)))
                    path = await bot.extract(video, output, '240')
                    self.assertGreater(path.stat().st_size, 0)
                    path.unlink()
                    with self.assertRaises(bot.Notice):
                        await bot.extract(url, output, '9999')
                finally:
                    await asyncio.to_thread(server.shutdown)
                    thread.join()
