"""Offline regression tests. All HTTP requests and Telegram sends are mocked."""
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import post


class BotTest(unittest.TestCase):
  def setUp(self):
    self.stack = self.enterContext(redirect_stdout(io.StringIO()))
    self.enterContext(patch.object(post, 'GROQ_KEY', 'test'))
    self.enterContext(patch.object(post, 'LEONARDO_KEY', 'test'))
    self.http = self.enterContext(patch.object(post.requests, 'post', side_effect=AssertionError('Unexpected HTTP')))
    self.get = self.enterContext(patch.object(post.requests, 'get', side_effect=AssertionError('Unexpected HTTP')))
    self.put = self.enterContext(patch.object(post.requests, 'put', side_effect=AssertionError('Unexpected HTTP')))
    self.photo = self.enterContext(patch.object(post, 'send_photo', return_value=1234))
    self.text = self.enterContext(patch.object(post, 'send_text', return_value=1235))
    self.history = json.loads(Path(__file__).with_name('history.json').read_text())
    self.repeated = next(entry['caption'] for entry in self.history if 'Yaxshi logo' in entry.get('caption', ''))

  @staticmethod
  def reply(content, finish='stop'):
    return Mock(ok=True, json=Mock(return_value={
      'choices': [{'message': {'content': content}, 'finish_reason': finish}]
    }))

  def run_slot(self):
    return post.post_one('logo', post.RUBRICS['logo'], '11:30', self.history)

  def assert_not_sent(self):
    self.photo.assert_not_called()
    self.text.assert_not_called()

  def test_model_unavailable_never_sends_fallback(self):
    self.http.side_effect = [Mock(ok=False, status_code=404)]
    with self.assertRaises(post.PostSkipped):
      self.run_slot()
    self.assertEqual(self.http.call_count, 1)
    self.assert_not_sent()

  def test_repeated_caption_rejected_before_review_or_image(self):
    reformatted = '<b>' + self.repeated.upper().replace("'", "’").replace('—', '-') + '</b>'
    self.http.side_effect = [self.reply(reformatted)] * post.MAX_QUALITY_RETRIES
    with self.assertRaises(post.PostSkipped):
      self.run_slot()
    self.assertEqual(self.http.call_count, post.MAX_QUALITY_RETRIES)
    self.assertTrue(all('response_format' not in call.kwargs['json'] for call in self.http.call_args_list))
    self.assert_not_sent()

  def test_reviewer_unavailable_does_not_send(self):
    self.http.side_effect = [self.reply('Optik tekislashni qora fonda tekshiring.'), Mock(ok=False, status_code=429)]
    with self.assertRaises(post.PostSkipped):
      self.run_slot()
    self.assert_not_sent()

  def test_invalid_review_cannot_pass(self):
    self.http.side_effect = [self.reply('Optik tekislashni qora fonda tekshiring.'), self.reply('{"passed":"true"}')]
    with self.assertRaises(post.PostSkipped):
      self.run_slot()
    self.assert_not_sent()

  def test_all_reviews_reject_does_not_send_last_attempt(self):
    self.http.side_effect = [
      self.reply('Optik tekislashni qora fonda tekshiring.'), self.reply('{"passed":false}')
    ] * post.MAX_QUALITY_RETRIES
    with self.assertRaises(post.PostSkipped):
      self.run_slot()
    self.assert_not_sent()

  def test_image_review_rejection_never_calls_generator_or_telegram(self):
    self.http.side_effect = [
      self.reply('Optik tekislashni qora fonda tekshiring.'), self.reply('{"passed":true}'),
      *([self.reply('{"passed":false}')] * post.MAX_QUALITY_RETRIES),
    ]
    with self.assertRaises(post.PostSkipped):
      self.run_slot()
    self.assertTrue(all(call.args[0].startswith('https://api.groq.com/') for call in self.http.call_args_list))
    self.assert_not_sent()

  def test_image_service_failure_does_not_fall_back_to_text(self):
    self.http.side_effect = [
      self.reply('Optik tekislashni qora fonda tekshiring.'), self.reply('{"passed":true}'),
      self.reply('{"passed":true}'), Mock(ok=False), Mock(ok=False, text='Offline error'),
    ]
    with self.assertRaises(Exception):
      self.run_slot()
    self.assertEqual(self.http.call_count, 5)
    self.assert_not_sent()

  def test_fresh_caption_after_duplicate_is_eligible_to_send(self):
    caption = '<b>Optik tekislash</b>ni qora fonda tekshiring.'
    self.http.side_effect = [self.reply(self.repeated), self.reply(caption), self.reply('{"passed":true}')]
    with patch.object(post, 'generate_image', return_value='https://example.test/image.png'):
      entry = self.run_slot()
    self.photo.assert_called_once()
    self.text.assert_not_called()
    self.assertEqual(entry['caption'], caption)
    self.assertEqual(entry['attempts'], 2)
    self.assertTrue(all(call.kwargs['json']['model'] == post.GROQ_MODEL for call in self.http.call_args_list))

  def test_missing_history_blocks_main(self):
    with patch.object(post, 'check_env', return_value=True), patch.object(post, 'gh_get', side_effect=[
      ({'enabled': True}, 'schedule-sha'), (None, None),
    ]):
      with self.assertRaises(RuntimeError):
        post.main()
    self.http.assert_not_called()
    self.assert_not_sent()


if __name__ == '__main__':
  unittest.main()
