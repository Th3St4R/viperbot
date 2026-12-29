import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import bot

URL = 'https://youtu.be/abc'
INFO = {'title': 'ویدیو', 'formats': [{'height': 720, 'vcodec': 'avc', 'acodec': 'aac'},
                                    {'height': 720}, {'height': 1080, 'has_drm': True}]}


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = bot.Downloader(None, 'dummy', 1)
        self.bot.call = AsyncMock(return_value={'message_id': 9})

    def test_links(self):
        self.assertTrue(bot.supported(URL))
        self.assertTrue(bot.supported('https://www.instagram.com/reel/123/'))
        for url in ['https://youtube.com@localhost/a', 'https://notyoutube.com/v',
                    'https://youtube.com.local/v', 'file:///etc/hosts', 'https://[bad',
                    URL + ' extra', 'https://x.com:8080/a', 'https://127.0.0.1/x']:
            self.assertFalse(bot.supported(url))

    def test_formats(self):
        self.assertEqual(list(bot.options(INFO)), ['720', 'mp3'])
        self.assertEqual(list(bot.options({'formats': [{'vcodec': 'none'}]})), ['mp3'])
        for info in [{}, {'is_live': True}, {'_type': 'playlist'}]:
            with self.assertRaises(bot.Notice):
                bot.options(info)

    async def test_dispatch(self):
        await self.bot.handle({'message': {'chat': {'id': 1, 'type': 'group'}, 'text': URL}})
        self.bot.call.assert_not_called()
        msg = {'chat': {'id': 1, 'type': 'private'}, 'text': URL}
        with patch('bot.extract', new=AsyncMock(return_value=INFO)):
            await self.bot.handle({'message': msg})
            await asyncio.sleep(0)
            key, task, future = self.bot.jobs[1]
            await self.bot.handle({'message': msg})
            self.assertIs(task, self.bot.jobs[1][1])
            for sender, data in [(2, key + ':mp3'), (1, 'old:mp3')]:
                await self.bot.handle({'callback_query': {'message': msg, 'id': '1',
                                       'from': {'id': sender}, 'data': data}})
                self.assertFalse(future.done())
            await self.bot.handle({'message': dict(msg, text='/cancel')})
            await task
            await asyncio.sleep(0)
            self.assertFalse(self.bot.jobs)

    async def test_transfer(self):
        for choice, ext, method in [('720', '.mp4', 'sendVideo'), ('mp3', '.mp3', 'sendAudio')]:
            async def fake(url, folder, fmt=None):
                if not fmt:
                    return INFO
                self.output = Path(folder, 'media' + ext)
                self.output.write_bytes(b'example')
                return self.output
            future = asyncio.get_running_loop().create_future()
            future.set_result(choice)
            with patch('bot.extract', fake):
                await self.bot.process(1, URL, 'key', future)
            self.assertEqual(self.bot.call.await_args_list[-2].args[0], method)
            self.assertFalse(self.output.parent.exists())

    async def test_limits_and_isolation(self):
        proc = AsyncMock()
        proc.returncode = 0
        proc.communicate.return_value = (b'', None)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, BOT_TOKEN='secret'), \
                patch('asyncio.create_subprocess_exec', return_value=proc) as start:
            with Path(folder, 'media.mp4').open('wb') as stream:
                stream.truncate(bot.LIMIT + 1)
            with self.assertRaises(bot.Notice):
                await bot.extract(URL, folder, '720')
            self.assertNotIn('BOT_TOKEN', start.call_args.kwargs['env'])
            self.assertEqual(start.call_args.args[-2:], ('--', URL))
