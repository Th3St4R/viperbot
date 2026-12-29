import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import bot


class Music(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = bot.Downloader(MagicMock(), 'unused', 1)
        self.bot.call = AsyncMock(return_value={'message_id': 3})
        self.bot.audd = 'test'
        self.cb = {'from': {'id': 1}, 'message': {'chat': {'id': 1, 'type': 'private'}},
                   'id': '123', 'data': 'music:key'}

    async def test_recognition(self):
        response = self.bot.session.post.return_value.__aenter__.return_value
        response.json = AsyncMock(return_value={'status': 'success', 'result': {
            'artist': 'Test', 'title': 'Track', 'song_link': 'https://lis.tn/abc'}})
        with patch('bot.sample', AsyncMock(return_value=b'sample')):
            button = await self.bot.music_button(1, 'key', None, 25, {})
        self.assertIn('music:key', button['reply_markup'])
        self.bot.session.post.assert_not_called()
        await self.bot.handle({'callback_query': dict(self.cb, **{'from': {'id': 9}})})
        self.assertIn('key', self.bot.clips)
        await self.bot.handle({'callback_query': self.cb})
        await self.bot.lookups[1]
        args = self.bot.call.await_args.kwargs
        self.assertIn('Track', args['text'])
        self.assertIn('https://lis.tn/abc', args['reply_markup'])
        await self.bot.handle({'callback_query': self.cb})
        self.bot.session.post.assert_called_once()

    async def test_catalog(self):
        self.bot.audd = ''
        self.assertFalse(await self.bot.music_button(1, 'key', None, 30, {}))
        track = {'artist': 'A', 'title': 'Test'}
        with tempfile.TemporaryDirectory() as root, patch.object(bot, '__file__', root + '/bot.py'):
            folder = Path(root, 'public-music')
            folder.mkdir()
            (folder / 'A - Test.mp3').write_bytes(b'test')
            self.assertIsNone(bot.library_file('../A', 'Test'))
            self.assertIsNone(bot.library_file('B', 'Test'))
            await self.bot.music_button(1, 'key', None, 30, track)
            await self.bot.handle({'callback_query': self.cb})
            await self.bot.lookups[1]
            self.assertEqual(self.bot.call.await_args.args[0], 'sendAudio')
            self.bot.session.post.assert_not_called()

    async def test_sampling(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, 'clip.mp4')
            proc = await asyncio.create_subprocess_exec(
                'ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'anullsrc',
                '-t', '15', '-c:a', 'aac', str(target))
            self.assertEqual(await proc.wait(), 0)
            self.assertTrue(140000 < len(await bot.sample(target, 15)) < 150000)
