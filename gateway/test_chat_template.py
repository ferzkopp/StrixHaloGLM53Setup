"""Tests for chat-template.py (standard library)."""
import contextlib
import importlib.util
import io
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "chat_template", Path(__file__).resolve().parent.parent / "chat-template.py")
chat_template = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chat_template)

TEMPLATE = (
    "[gMASK]<sop>\n"
    "{%- set effective_reasoning_effort = reasoning_effort if reasoning_effort is defined and "
    "reasoning_effort in ['low', 'high'] else 'max' -%}\n"
    + chat_template.START_MARKER + "\n"
    "{%- for m in messages -%}\n"
    + chat_template.USER_TURN + "\n"
    "{%- elif m.role == 'assistant' -%}<|assistant|>{{ m.content }}\n"
    "{%- endif -%}\n{%- endfor -%}"
)


def gguf_string(text):
    data = text.encode("utf-8")
    return struct.pack("<Q", len(data)) + data


def gguf(metadata):
    """Encode (key, type, payload bytes) entries as GGUF v3 metadata."""
    body = b"".join(gguf_string(key) + struct.pack("<I", kind) + payload for key, kind, payload in metadata)
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(metadata)) + body


class ChatTemplateTests(unittest.TestCase):
    def write_model(self, template=TEMPLATE):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        tokens = b"".join(gguf_string(token) for token in ("<sop>", "hello", "world"))
        metadata = [
            ("general.architecture", 8, gguf_string("glm")),
            ("glm.block_count", 4, struct.pack("<I", 46)),
            ("glm.rope_freq_base", 6, struct.pack("<f", 1e6)),
            ("tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 3) + tokens),
            ("tokenizer.ggml.token_type", 9, struct.pack("<IQ", 5, 3) + struct.pack("<3i", 1, 1, 1)),
            ("tokenizer.ggml.add_bos", 7, b"\x01"),
        ]
        if template is not None:
            metadata.append((chat_template.TEMPLATE_KEY, 8, gguf_string(template)))
        model = Path(directory.name, "model.gguf")
        model.write_bytes(gguf(metadata))
        return model, Path(directory.name, "chat-template.jinja")

    def run_main(self, model, output, mode):
        environment = {} if mode is None else {"GLM_EFFORT_MARKER": mode}
        with patch.dict(os.environ, environment, clear=False), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            if mode is None:
                os.environ.pop("GLM_EFFORT_MARKER", None)
            status = chat_template.main(["chat-template.py", str(model), str(output)])
        return status, errors.getvalue()

    def test_reads_the_template_after_other_metadata_types(self):
        model, _ = self.write_model()
        self.assertEqual(chat_template.read_template(model), TEMPLATE)

    def test_turn_mode_moves_the_marker_after_the_last_user_message(self):
        model, output = self.write_model()
        self.assertEqual(self.run_main(model, output, "turn"), (0, ""))
        written = output.read_text(encoding="utf-8")
        self.assertNotIn(chat_template.START_MARKER, written)
        self.assertIn(chat_template.SENTINEL, written)
        self.assertIn(chat_template.USER_TURN + chat_template.TURN_MARKER, written)
        # The request normalizer detects the turn template by this text.
        self.assertIn("glm53-effort-marker: turn", written)

    def test_start_mode_and_unexpected_templates_keep_the_model_template(self):
        changed = TEMPLATE.replace("<|user|>", "<|user|> ")
        for mode, template, warning in [(None, TEMPLATE, ""), ("start", TEMPLATE, ""),
                                        ("turn", changed, "template changed"),
                                        ("other", TEMPLATE, "unknown GLM_EFFORT_MARKER")]:
            with self.subTest(mode=mode, warning=warning):
                model, output = self.write_model(template)
                status, errors = self.run_main(model, output, mode)
                self.assertEqual(status, 0)
                self.assertEqual(output.read_text(encoding="utf-8"), template)
                self.assertIn(warning, errors)

    def test_missing_template_refuses_startup(self):
        model, output = self.write_model(template=None)
        status, errors = self.run_main(model, output, "turn")
        self.assertEqual(status, 78)
        self.assertIn("cannot read the chat template", errors)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
