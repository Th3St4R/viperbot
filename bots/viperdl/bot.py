"""VIPERDL • private-chat Telegram downloader."""
import asyncio
import json
import logging
import os
from pathlib import Path
import re
import secrets
import signal
import tempfile
from urllib.parse import quote, urlsplit

import aiohttp

LIMIT = 49_000_000
DOMAINS = ("youtube.com", "youtu.be", "instagram.com", "tiktok.com", "x.com",
           "twitter.com", "vimeo.com", "soundcloud.com", "facebook.com", "fb.watch")
WELCOME = ("🐍 VIPERDL | دانلودر وایپر\n\n"
           "لینک عمومی یک ویدیو یا آهنگ رو بفرست تا کیفیت‌های موجود رو ببینی.\n"
           "یوتیوب، اینستاگرام، تیک‌تاک، ایکس، فیسبوک، ویمیو و ساوندکلاود\n\n"
           "حداکثر حجم فایل ۴۹ مگابایت • لغو با /cancel\n"
           "فقط محتوایی رو دانلود کن که اجازهٔ ذخیره‌اش رو داری.")
SPONSOR = [{"text": "⚡ VIPER PING", "url": "https://t.me/viperping"}]


class Notice(Exception):
    pass


def supported(url):
    if len(url) > 2048 or re.search(r'[\s\\\x00-\x1f]', url):
        return False
    try:
        u = urlsplit(url)
        return (u.scheme == 'https' and u.path not in ('', '/') and
                re.fullmatch('[a-zA-Z0-9.-]+', u.netloc) is not None and
                any(u.hostname == d or u.hostname.endswith('.' + d) for d in DOMAINS))
    except ValueError:
        return False


def options(info):
    if info.get('is_live') or info.get('_type') in ('playlist', 'multi_video'):
        raise Notice("لینک یک ویدیوی تکی و غیرزنده رو بفرست.")
    formats = [f for f in info.get('formats', []) if not f.get('has_drm')]
    heights = sorted({f['height'] for f in formats if f.get('vcodec') != 'none'
                      and isinstance(f.get('height'), int) and f['height'] > 0}, reverse=True)
    choices = {str(h): f'🎬 {h}p' for h in heights[:16]}
    if any(f.get('acodec') != 'none' for f in formats):
        choices['mp3'] = '🎧 MP3'
    if not choices:
        raise Notice("فرمت قابل دانلود پیدا نشد.")
    return choices


async def extract(url, folder, choice=None):
    args = ['yt-dlp', '--ignore-config', '--no-cache-dir', '--no-playlist',
            '--playlist-end', '1', '--js-runtimes', 'node', '--socket-timeout', '12',
            '--retries', '2', '--fragment-retries', '2', '--quiet', '--no-warnings']
    if choice is None:
        args += ['-J']
    else:
        args += ['--max-filesize', str(LIMIT), '-o', 'media.%(ext)s']
        if choice == 'mp3':
            args += ['-f', 'ba/b', '-x', '--audio-format', 'mp3', '--audio-quality', '160K']
        else:
            h = int(choice)
            args += ['-f', f'b[height={h}][ext=mp4]/bv[height={h}][ext=mp4]+ba[ext=m4a]/b[height={h}]/bv[height={h}]+ba',
                     '--merge-output-format', 'mp4/mkv']
    proc = await asyncio.create_subprocess_exec(
        *args, '--', url, cwd=folder, start_new_session=True,
        env={'PATH': os.environ['PATH'], 'HOME': folder, 'LANG': 'C.UTF-8'},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        data, _ = await asyncio.wait_for(proc.communicate(), 60 if choice is None else 420)
    finally:
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await proc.wait()
    if proc.returncode:
        raise Notice("دریافت فایل انجام نشد. ممکنه لینک محدود باشه یا حجم زیاد باشه. لینک یا کیفیت دیگه‌ای رو امتحان کن.")
    if choice is None:
        return json.loads(data)
    files = [p for p in Path(folder).glob('media.*') if p.suffix in
             (('.mp3',) if choice == 'mp3' else ('.webm', '.mp4', '.mkv', '.mov', '.flv'))]
    if len(files) != 1 or not 0 < files[0].stat().st_size <= LIMIT:
        raise Notice("فایل آماده نشد یا بیشتر از ۴۹ مگابایته. کیفیت پایین‌تری رو امتحان کن.")
    return files[0]


async def sample(path, duration):
    start = max(0, min(30, (duration - 12) // 2))
    proc = await asyncio.create_subprocess_exec(
        'ffmpeg', '-nostdin', '-loglevel', 'error', '-protocol_whitelist', 'file,pipe',
        '-ss', str(start), '-i', str(path), '-vn', '-t', '12', '-ac', '1',
        '-ar', '44100', '-map_metadata', '-1', '-b:a', '96k', '-f', 'mp3', 'pipe:1',
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env={'PATH': os.environ['PATH']})
    try:
        data, _ = await asyncio.wait_for(proc.communicate(), 10)
        return data if not proc.returncode and 500 < len(data) < 160000 else None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def library_file(artist, title):
    # Only files explicitly placed by the operator in this instance's public catalog.
    name = f'{artist} - {title}.mp3'
    if not artist or not title or '/' in name or '\x00' in name or len(name.encode()) > 255:
        return None
    path = Path(__file__).parent / 'public-music' / name
    if not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= LIMIT:
        return path


class Downloader:
    def __init__(self, session, token, admin):
        self.session = session
        self.api = f'https://api.telegram.org/bot{token}/'
        self.admin = admin
        self.jobs = {}
        self.slots = asyncio.Semaphore(2)
        self.sent = 0
        self.clips = {}
        self.lookups = {}
        self.audd = os.getenv('AUDD_TOKEN', '')

    async def call(self, method, **fields):
        async with self.session.post(self.api + method, data=fields, allow_redirects=False) as response:
            result = await response.json()
            if not result.get('ok'):
                raise RuntimeError(method, result.get('error_code'))
            return result['result']

    async def message(self, uid, text, rows=None, mid=None):
        data = dict(chat_id=str(uid), text=text,
                    reply_markup=json.dumps({'inline_keyboard': (rows or []) + [SPONSOR]}))
        if mid:
            return await self.call('editMessageText', message_id=str(mid), **data)
        return await self.call('sendMessage', **data)

    async def music_button(self, uid, key, path, duration, track):
        clip = None
        if self.audd:
            try:
                clip = await sample(path, duration)
            except (OSError, TimeoutError):
                logging.warning('Cannot sample video')
        if not clip and not track.get('title'):
            return {}
        if len(self.clips) >= 128:
            self.clips.pop(next(iter(self.clips)))
        self.clips[key] = (uid, clip, track)
        asyncio.get_running_loop().call_later(600, self.clips.pop, key, None)
        label = '🎵 شناسایی موزیک' if clip else '🎵 مشخصات موزیک'
        rows = [[{'text': label, 'callback_data': 'music:' + key}]]
        note = 'با کلیک، تا ۱۲ ثانیه صدا به AudD ارسال می‌شه.' if clip else 'بر اساس اطلاعات ویدیو'
        return dict(reply_markup=json.dumps({'inline_keyboard': rows}),
                    caption_note=f'\n\n{note} • ۱۰ دقیقه')

    async def identify(self, uid, clip, track):
        try:
            async with self.slots:
                result = None
                if clip:
                    form = aiohttp.FormData()
                    form.add_field('api_token', self.audd)
                    form.add_field('file', clip, filename='sample.mp3', content_type='audio/mpeg')
                    async with self.session.post('https://api.audd.io/', data=form,
                                                 allow_redirects=False, timeout=20) as response:
                        data = await response.json(content_type=None)
                        if data.get('status') != 'success':
                            raise ValueError('AudD')
                        result = data.get('result')
                source = '🎵 آهنگ شناسایی شد' if result else '🎵 طبق اطلاعات ویدیو'
                song = result or track
                title = (song.get('title') or '').strip()
                artist = (song.get('artist') or '').strip()
                if not title:
                    await self.message(uid, 'آهنگی توی این بخش تشخیص داده نشد.')
                    return
                url = song.get('song_link') or ''
                if not re.fullmatch(r'https://lis\.tn/[A-Za-z0-9._%-]+', url):
                    url = 'https://music.apple.com/us/search?term=' + quote((artist + ' ' + title)[:100], safe='')
                rows = [[{'text': '🎧 پخش و جست‌وجو', 'url': url}]]
                path = library_file(artist, title)
                text = f"{source}\n🎶 {title[:180]}\n🎤 {artist[:180] or 'نامشخص'}"
                if not path:
                    text += '\n\nفایل این آهنگ در آرشیو ربات موجود نیست.'
                await self.message(uid, text, rows)
                if path:
                    with path.open('rb') as stream:
                        await self.call('sendAudio', chat_id=str(uid), audio=stream,
                                        title=title, performer=artist)
        except Exception as error:
            logging.warning('Music lookup: %s', type(error).__name__)
            await self.message(uid, 'شناسایی یا ارسال موزیک انجام نشد. کمی بعد دوباره امتحان کن.')

    async def music_click(self, cb, uid, key):
        item = self.clips.get(key)
        if not item or item[0] != uid or cb['from']['id'] != uid:
            note = 'این درخواست موجود نیست یا منقضی شده.'
        elif uid in self.lookups or len(self.lookups) >= 8:
            note = 'درخواست در حال پردازشه. کمی صبر کن.'
        else:
            self.clips.pop(key)
            task = asyncio.create_task(self.identify(*item))
            self.lookups[uid] = task
            def done(finished):
                self.lookups.pop(uid, None)
                if not finished.cancelled() and finished.exception():
                    logging.warning('Cannot deliver music result')
            task.add_done_callback(done)
            note = '🔎 در حال جست‌وجوی موزیک…'
        await self.call('answerCallbackQuery', callback_query_id=cb['id'], text=note)

    async def process(self, uid, url, key, selection):
        mid = None
        cancel = [{"text": "✖ لغو", "callback_data": key + ':cancel'}]

        async def status(text, rows=None):
            nonlocal mid
            result = await self.message(uid, text, rows, mid)
            mid = result['message_id']

        try:
            await status("⏳ در صف بررسی لینک…", [cancel])
            with tempfile.TemporaryDirectory() as folder:
                async with self.slots:
                    info = await extract(url, folder)
                choices = options(info)
                title = (info.get('title') or 'VIPERDL')[:140]
                duration = int(info.get('duration') or 0)
                track = dict(title=info.get('track'), artist=info.get('artist'))
                del info
                label = f"{title}\n⏱ {duration//60}:{duration%60:02d}" if duration else title
                buttons = [dict(text=v, callback_data=key + ':' + k) for k, v in choices.items()]
                rows = [buttons[i:i+2] for i in range(0, len(buttons), 2)]
                await status(label + "\n\nفرمت رو انتخاب کن 👇", rows + [cancel])
                choice = await asyncio.wait_for(selection, 300)
                if choice not in choices:
                    raise Notice("این گزینه معتبر نیست. دوباره لینک رو بفرست.")
                await status("⏳ در صف دانلود…", [cancel])
                async with self.slots:
                    await status("⬇️ در حال دانلود " + choices[choice], [cancel])
                    path = await extract(url, folder, choice)
                    await status("📤 در حال ارسال فایل…", [cancel])
                    kind = {'.mp3': 'audio', '.mp4': 'video'}.get(path.suffix, 'document')
                    extra = {}
                    if kind != 'audio':
                        extra = await self.music_button(uid, key, path, duration, track)
                    note = extra.pop('caption_note', '')
                    with path.open('rb') as stream:
                        await self.call('send' + kind.title(), chat_id=str(uid),
                                        caption=title + '\n🐍 VIPERDL' + note, **extra, **{kind: stream})
                    self.sent += 1
            await status("✅ ارسال شد. لینک بعدی رو بفرست.")
        except asyncio.CancelledError:
            await status("درخواست لغو شد.")
        except Notice as error:
            await status(str(error))
        except TimeoutError:
            await status("مهلت درخواست تموم شد. لینک رو دوباره بفرست.")
        except Exception as error:
            logging.warning('Job failed: %s', type(error).__name__)
            await status("خطا در دریافت یا ارسال فایل. کمی بعد دوباره امتحان کن.")

    def finish(self, uid, task):
        self.jobs.pop(uid, None)
        if not task.cancelled() and task.exception():
            logging.warning('Telegram status unavailable')

    async def handle(self, update):
        cb = update.get('callback_query', {})
        msg = cb.get('message') or update.get('message', {})
        if msg.get('chat', {}).get('type') != 'private':
            return
        uid = msg['chat']['id']
        job = self.jobs.get(uid)
        if cb:
            key, _, action = cb.get('data', '').partition(':')
            if key == 'music':
                return await self.music_click(cb, uid, action)
            valid = job and key == job[0] and cb['from']['id'] == uid
            if valid:
                if action == 'cancel':
                    job[1].cancel()
                elif not job[2].done():
                    job[2].set_result(action)
            await self.call('answerCallbackQuery', callback_query_id=cb['id'],
                            text='' if valid else 'این درخواست منقضی شده.')
            return
        text = msg.get('text', '').strip()
        if text in ('/start', '/help'):
            return await self.message(uid, WELCOME)
        if text == '/stats' and uid == self.admin:
            return await self.message(uid, f'درخواست‌های باز {len(self.jobs)}\nارسال موفق از زمان اجرا {self.sent}')
        if text == '/cancel':
            if job:
                job[1].cancel()
                return
            return await self.message(uid, "درخواست فعالی نداری.")
        if job:
            return await self.message(uid, "اول درخواست قبلی رو تکمیل یا /cancel کن.")
        if not supported(text):
            return await self.message(uid, "یک لینک HTTPS معتبر بفرست. راهنما /help")
        if len(self.jobs) >= 24:
            return await self.message(uid, "صف پره. کمی بعد دوباره امتحان کن.")
        key = secrets.token_hex(6)
        selection = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(self.process(uid, text, key, selection))
        self.jobs[uid] = (key, task, selection)
        task.add_done_callback(lambda t: self.finish(uid, t))

    async def run(self):
        offset = 0
        await self.call('getMe')
        while True:
            try:
                updates = await self.call('getUpdates', offset=str(offset), timeout='30',
                                          allowed_updates='["message","callback_query"]')
                for update in updates:
                    offset = update['update_id'] + 1
                    await self.handle(update)
                    await asyncio.sleep(0)
            except Exception as error:
                logging.warning('Polling: %s', type(error).__name__)
                await asyncio.sleep(4)


async def main():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180)) as session:
        await Downloader(session, os.environ['BOT_TOKEN'], int(os.environ['ADMIN_ID'])).run()


if __name__ == '__main__':
    asyncio.run(main())
