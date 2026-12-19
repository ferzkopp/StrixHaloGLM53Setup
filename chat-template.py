#!/usr/bin/env python3
"""Write GLM's chat template for llama-server, optionally with turn effort markers.

Usage: chat-template.py MODEL.gguf OUTPUT.jinja   (glm53.service runs it before llama-server)

GLM_EFFORT_MARKER selects where the reasoning effort marker goes:
  start  the model's own template: "<|system|>Reasoning Effort: X" opens the prompt.
  turn   the marker follows the last user message instead. A different effort then
         changes only the end of the prompt, so llama-server keeps its prompt cache;
         the request normalizer adds each earlier turn's marker (docs/performance.md).
If the embedded template does not contain the expected text, the model's own template
is written unchanged and a warning is printed.
"""
import os
import struct
import sys

TEMPLATE_KEY = "tokenizer.chat_template"
SENTINEL = "{#- glm53-effort-marker: turn (after the last user message) -#}"
START_MARKER = ("{%- if effective_reasoning_effort is not none -%}<|system|>Reasoning Effort: "
                "{{ effective_reasoning_effort | capitalize }}{%- endif -%}")
USER_TURN = "{%- if m.role == 'user' -%}<|user|>{{ visible_text(m.content) }}"
TURN_MARKER = ("{%- if loop.index0 == ns.last_user_index and effective_reasoning_effort is not none -%}"
               "<|system|>Reasoning Effort: {{ effective_reasoning_effort | capitalize }}{%- endif -%}")

# GGUF metadata value types: fixed-size scalars, 8 = string, 9 = array.
SCALARS = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}


def read_template(path):
    """Return the chat template from a GGUF file's metadata (standard library only)."""
    with open(path, "rb") as handle:
        def read(size):
            data = handle.read(size)
            if len(data) != size:
                raise ValueError("truncated GGUF metadata")
            return data

        def number(fmt):
            return struct.unpack("<" + fmt, read(struct.calcsize(fmt)))[0]

        def string():
            return read(number("Q")).decode("utf-8")

        def skip(kind):
            if kind in SCALARS:
                handle.seek(SCALARS[kind], 1)
            elif kind == 8:
                handle.seek(number("Q"), 1)
            elif kind == 9:
                item, count = number("I"), number("Q")
                if item in SCALARS:
                    handle.seek(SCALARS[item] * count, 1)
                else:
                    for _ in range(count):
                        skip(item)
            else:
                raise ValueError(f"unknown GGUF value type {kind}")

        if read(4) != b"GGUF" or number("I") < 2:
            raise ValueError(f"{path} is not a GGUF v2+ file")
        number("Q")  # tensor count
        for _ in range(number("Q")):
            key, kind = string(), number("I")
            if key == TEMPLATE_KEY and kind == 8:
                return string()
            skip(kind)
    raise ValueError(f"{path} has no {TEMPLATE_KEY}")


def turn_template(template):
    """Move the effort marker after the last user message, or return None if unexpected."""
    if template.count(START_MARKER) != 1 or template.count(USER_TURN) != 1:
        return None
    return (template.replace(START_MARKER, SENTINEL)
            .replace(USER_TURN, USER_TURN + TURN_MARKER))


def main(argv):
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    mode = os.environ.get("GLM_EFFORT_MARKER", "start").strip() or "start"
    try:
        template = read_template(argv[1])
    except (OSError, ValueError, UnicodeError, struct.error) as error:
        print(f"GLM startup refused: cannot read the chat template: {error}", file=sys.stderr)
        return 78
    if mode == "turn":
        patched = turn_template(template)
        if patched is None:
            print("WARNING: the model's chat template changed; using it unchanged, with the effort "
                  "marker at the start of the prompt (GLM_EFFORT_MARKER=turn ignored).", file=sys.stderr)
        else:
            template = patched
    elif mode != "start":
        print(f"WARNING: unknown GLM_EFFORT_MARKER={mode!r}; using the model's template.", file=sys.stderr)
    with open(argv[2], "w", encoding="utf-8") as handle:
        # llama-server drops the trailing newline of embedded templates too.
        handle.write(template.rstrip("\n"))
    print(f"Chat template: effort marker {'after the last user message' if SENTINEL in template else 'at the start'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
