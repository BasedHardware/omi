"""Regression tests for the backend OpenAI gateway boundary."""

import ast
import unittest

from check_openai_gateway_boundary import OpenAISignals


class OpenAIGatewayBoundaryTest(unittest.TestCase):
    def test_langchain_chat_models_import_is_counted_as_direct_sdk_access(self):
        for import_line, client in (
            ('from langchain_openai.chat_models import ChatOpenAI', 'ChatOpenAI'),
            ('from langchain_openai.chat_models import ChatOpenAI as DirectChat', 'DirectChat'),
        ):
            with self.subTest(import_line=import_line):
                tree = ast.parse(f'{import_line}\n{client}(model="gpt-4o-mini")\n')
                signals = OpenAISignals(tree).locations
                self.assertEqual(signals, {('<module>', 'langchain_openai.ChatOpenAI'): [(2, 0)]})


if __name__ == '__main__':
    unittest.main()
