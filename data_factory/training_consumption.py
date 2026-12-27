"""Offline tokenizer, chat/FIM templates, loss masks and tiny gradient smoke.

No model download, tokenizer download or network call is performed.  The
tokenizer is a deterministic byte-level vocabulary plus explicit special
tokens.  The tiny bigram language model is implemented in pure Python and is
used only to prove that exported JSONL can be consumed with finite loss and a
non-zero, applicable gradient update.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import random
from pathlib import Path

from .common.schema import canonical, parse

TOKENIZER_VERSION = "df-offline-byte-tokenizer-0.1"
TEMPLATE_VERSION = "df-eight-view-chat-template-0.1"
CONSUMPTION_VERSION = "df-training-consumption-0.1"

SPECIAL_TOKENS = (
    "<pad>",
    "<bos>",
    "<eos>",
    "<system>",
    "<user>",
    "<assistant>",
    "<tool>",
    "<fim_prefix>",
    "<fim_suffix>",
    "<fim_middle>",
)
SPECIAL_IDS = {name: index for index, name in enumerate(SPECIAL_TOKENS)}
SPECIAL_NAMES_BY_ID = {index: name for name, index in SPECIAL_IDS.items()}
BYTE_OFFSET = len(SPECIAL_TOKENS)
VOCAB_SIZE = BYTE_OFFSET + 256
ROLE_SPECIAL = {
    "system": "<system>",
    "user": "<user>",
    "assistant": "<assistant>",
    "tool": "<tool>",
}


class OfflineByteTokenizer:
    """Deterministic byte tokenizer with explicit special tokens."""

    version = TOKENIZER_VERSION
    vocab_size = VOCAB_SIZE
    special_tokens = SPECIAL_TOKENS
    pad_id = SPECIAL_IDS["<pad>"]
    bos_id = SPECIAL_IDS["<bos>"]
    eos_id = SPECIAL_IDS["<eos>"]
    fim_prefix_id = SPECIAL_IDS["<fim_prefix>"]
    fim_suffix_id = SPECIAL_IDS["<fim_suffix>"]
    fim_middle_id = SPECIAL_IDS["<fim_middle>"]

    def encode_bytes(self, text: str) -> list[int]:
        if not isinstance(text, str):
            raise TypeError("tokenizer text segment must be a string")
        return [BYTE_OFFSET + byte for byte in text.encode("utf-8")]

    def encode(self, text: str) -> list[int]:
        return self.encode_bytes(text)

    def decode(self, ids) -> str:
        buffer = bytearray()
        pieces = []
        for value in ids:
            value = int(value)
            if value in SPECIAL_NAMES_BY_ID:
                if buffer:
                    pieces.append(buffer.decode("utf-8", errors="strict"))
                    buffer = bytearray()
                pieces.append(SPECIAL_NAMES_BY_ID[value])
            elif BYTE_OFFSET <= value < VOCAB_SIZE:
                buffer.append(value - BYTE_OFFSET)
            else:
                raise ValueError("token id outside offline vocab")
        if buffer:
            pieces.append(buffer.decode("utf-8", errors="strict"))
        return "".join(pieces)

    def is_special(self, token_id) -> bool:
        return int(token_id) in SPECIAL_NAMES_BY_ID

    def descriptor(self):
        return {
            "name": "df-offline-byte-tokenizer",
            "version": self.version,
            "vocab_size": self.vocab_size,
            "special_tokens": {name: index for name, index in SPECIAL_IDS.items()},
            "byte_offset": BYTE_OFFSET,
            "network_required": False,
            "download_required": False,
            "implementation_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        }


def template_descriptor():
    return {
        "name": "df-eight-view-chat-template",
        "version": TEMPLATE_VERSION,
        "chat": "<bos> <role> content ... <assistant> completion <eos>",
        "fim": "<bos> <fim_prefix> prefix <fim_suffix> suffix <fim_middle> target <eos>",
        "completion_loss_only": True,
        "special_tokens_masked": True,
        "runtime_assembly_in_input": False,
        "implementation_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }


def _parse_metadata(row):
    raw = row.get("metadata_json")
    if isinstance(raw, dict):
        return copy.deepcopy(raw)
    if isinstance(raw, str) and raw.strip():
        value = parse(raw)
        if isinstance(value, dict):
            return value
    return {}


def _prompt_messages(row):
    prompt = row.get("prompt")
    if isinstance(prompt, list) and prompt:
        return copy.deepcopy(prompt)
    raise ValueError("row lacks prompt messages")


def _completion_messages(row):
    completion = row.get("completion")
    if isinstance(completion, list) and completion:
        return copy.deepcopy(completion)
    raise ValueError("row lacks completion messages")


def _append_special(tokenizer, sequence, mask, special_positions, role_spans, name):
    if name not in SPECIAL_IDS:
        raise ValueError("unknown special token: " + str(name))
    position = len(sequence)
    sequence.append(SPECIAL_IDS[name])
    mask.append(0)
    special_positions.append((position, name))
    return position


def _append_segment(tokenizer, sequence, mask, segments, name, text, *, supervised):
    start = len(sequence)
    tokens = tokenizer.encode_bytes(text)
    sequence.extend(tokens)
    mask.extend([1 if supervised else 0] * len(tokens))
    segments.append({
        "name": name,
        "start": start,
        "end": len(sequence),
        "supervised": bool(supervised),
        "token_count": len(tokens),
    })
    return start, len(sequence)


def _finish_example(tokenizer, row, metadata, sequence, mask, segments,
                    special_positions, *, example_format):
    labels = [token if mask[index] == 1 else -100
              for index, token in enumerate(sequence)]
    input_ids = list(sequence[:-1])
    targets = list(sequence[1:])
    weights = list(mask[1:])
    supervised_positions = [index for index, value in enumerate(mask) if value == 1]
    example = {
        "sample_id": row.get("sample_id"),
        "view_type": metadata.get("view_type"),
        "format": example_format,
        "sequence_ids": sequence,
        "loss_mask": mask,
        "labels": labels,
        "input_ids": input_ids,
        "targets": targets,
        "weights": weights,
        "supervised_positions": supervised_positions,
        "supervised_token_count": len(supervised_positions),
        "next_token_supervised_count": sum(weights),
        "special_positions": special_positions,
        "segments": segments,
        "tokenizer": tokenizer.descriptor(),
        "template_version": TEMPLATE_VERSION,
    }
    verify_example(example)
    return example


def build_chat_example(row, tokenizer=None):
    """Tokenize one exported row and build a strict completion-only loss mask."""
    tokenizer = tokenizer or OfflineByteTokenizer()
    metadata = _parse_metadata(row)
    view_type = str(metadata.get("view_type") or "")
    prompt = _prompt_messages(row)
    completion = _completion_messages(row)
    sequence, mask, segments, special_positions = [], [], [], []
    _append_special(tokenizer, sequence, mask, special_positions, segments, "<bos>")
    if view_type == "IMPLEMENTATION-FIM":
        user_messages = [message for message in prompt if message.get("role") == "user"]
        if not user_messages:
            raise ValueError("FIM row lacks a user message")
        payload = json.loads(user_messages[-1].get("content") or "{}")
        if not isinstance(payload, dict):
            raise ValueError("FIM user content must be a JSON object")
        prefix = payload.get("prefix")
        suffix = payload.get("suffix")
        if not isinstance(prefix, str) or not isinstance(suffix, str):
            raise ValueError("FIM row lacks string prefix and suffix")
        if not completion or completion[0].get("role") != "assistant":
            raise ValueError("FIM completion must be an assistant message")
        target = completion[0].get("content")
        if not isinstance(target, str):
            raise ValueError("FIM completion target must be text")
        if target and (target in prefix or target in suffix):
            raise ValueError("fim_target_in_prefix_or_suffix")
        _append_special(tokenizer, sequence, mask, special_positions, segments, "<fim_prefix>")
        _append_segment(tokenizer, sequence, mask, segments, "fim_prefix", prefix, supervised=False)
        _append_special(tokenizer, sequence, mask, special_positions, segments, "<fim_suffix>")
        _append_segment(tokenizer, sequence, mask, segments, "fim_suffix", suffix, supervised=False)
        _append_special(tokenizer, sequence, mask, special_positions, segments, "<fim_middle>")
        _append_segment(tokenizer, sequence, mask, segments, "fim_target", target, supervised=True)
        _append_special(tokenizer, sequence, mask, special_positions, segments, "<eos>")
        example = _finish_example(
            tokenizer, row, metadata, sequence, mask, segments, special_positions,
            example_format="fim")
        example["fim"] = {
            "prefix_bytes": len(prefix.encode("utf-8")),
            "suffix_bytes": len(suffix.encode("utf-8")),
            "target_bytes": len(target.encode("utf-8")),
            "target_sha256": hashlib.sha256(target.encode("utf-8")).hexdigest(),
        }
        return example

    for message in prompt:
        if not isinstance(message, dict):
            raise ValueError("prompt message must be an object")
        role = message.get("role")
        if role not in ROLE_SPECIAL:
            raise ValueError("unsupported prompt role: " + str(role))
        _append_special(tokenizer, sequence, mask, special_positions, segments, ROLE_SPECIAL[role])
        content = message.get("content")
        if not isinstance(content, str):
            raise ValueError("prompt content must be text")
        _append_segment(tokenizer, sequence, mask, segments, "prompt_" + role,
                        content, supervised=False)
    for message in completion:
        if not isinstance(message, dict) or message.get("role") != "assistant":
            raise ValueError("completion must contain assistant messages only")
        _append_special(tokenizer, sequence, mask, special_positions, segments, "<assistant>")
        content = message.get("content")
        if not isinstance(content, str):
            raise ValueError("completion content must be text")
        _append_segment(tokenizer, sequence, mask, segments, "completion_assistant",
                        content, supervised=True)
    _append_special(tokenizer, sequence, mask, special_positions, segments, "<eos>")
    return _finish_example(tokenizer, row, metadata, sequence, mask, segments,
                           special_positions, example_format="chat")


def verify_example(example, tokenizer=None):
    """Raise ValueError when role boundaries or loss masks are inconsistent."""
    tokenizer = tokenizer or OfflineByteTokenizer()
    sequence = example.get("sequence_ids")
    mask = example.get("loss_mask")
    labels = example.get("labels")
    input_ids = example.get("input_ids")
    targets = example.get("targets")
    weights = example.get("weights")
    if not all(isinstance(value, list) for value in (sequence, mask, labels, input_ids, targets, weights)):
        raise ValueError("example lacks token arrays")
    if not (len(sequence) == len(mask) == len(labels)) or len(sequence) < 2:
        raise ValueError("token/mask/label length mismatch")
    if not (len(input_ids) == len(targets) == len(weights) == len(sequence) - 1):
        raise ValueError("next-token arrays length mismatch")
    if input_ids != sequence[:-1] or targets != sequence[1:]:
        raise ValueError("next-token arrays are not aligned")
    if sum(1 for value in mask if value == 1) < 1:
        raise ValueError("example has no supervised token")
    special_positions = {int(position) for position, _name in example.get("special_positions") or []}
    actual_special_positions = {index for index, token in enumerate(sequence)
                                if tokenizer.is_special(token)}
    if actual_special_positions != special_positions:
        raise ValueError("special token positions do not match recorded boundaries")
    supervised_segments = [(int(seg["start"]), int(seg["end"]))
                           for seg in example.get("segments") or [] if seg.get("supervised")]
    expected_supervised = set()
    for start, end in supervised_segments:
        expected_supervised.update(range(start, end))
    actual_supervised = set()
    for index, (token, value, label) in enumerate(zip(sequence, mask, labels)):
        if value not in (0, 1):
            raise ValueError("loss mask must be binary")
        if tokenizer.is_special(token) and value != 0:
            raise ValueError("special token must be masked")
        if index in special_positions and value != 0:
            raise ValueError("role boundary/special position must be masked")
        if value == 0 and label != -100:
            raise ValueError("masked position must use ignore label -100")
        if value == 1:
            actual_supervised.add(index)
            if label != token:
                raise ValueError("supervised label differs from token")
            if tokenizer.is_special(token):
                raise ValueError("supervised token cannot be special")
    if actual_supervised != expected_supervised:
        raise ValueError("loss mask does not exactly cover supervised segments")
    if example.get("format") == "fim":
        special_names = [name for _position, name in example.get("special_positions") or []]
        for required in ("<fim_prefix>", "<fim_suffix>", "<fim_middle>"):
            if required not in special_names:
                raise ValueError("FIM example missing " + required)
        if len(supervised_segments) != 1:
            raise ValueError("FIM example must have exactly one supervised target segment")
    for index, target in enumerate(example["targets"]):
        expected_weight = mask[index + 1]
        if weights[index] != expected_weight:
            raise ValueError("next-token weight is not aligned with loss mask")
        if weights[index] and labels[index + 1] != target:
            raise ValueError("supervised target label mismatch")
    if not isinstance(example.get("tokenizer"), dict) or example["tokenizer"].get("vocab_size") != tokenizer.vocab_size:
        raise ValueError("tokenizer descriptor mismatch")
    return True


def _parse_jsonl(path):
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(parse(line))
    return rows


class TinyBigramModel:
    """A real, tiny next-token model implemented in pure Python."""

    def __init__(self, *, vocab_size=VOCAB_SIZE, dim=6, seed=1234):
        self.vocab_size = int(vocab_size)
        self.dim = int(dim)
        self.seed = int(seed)
        rng = random.Random(self.seed)
        scale = 0.04
        self.embedding = [[rng.uniform(-scale, scale) for _ in range(self.dim)]
                          for _ in range(self.vocab_size)]
        self.weight = [[rng.uniform(-scale, scale) for _ in range(self.vocab_size)]
                       for _ in range(self.dim)]
        self.bias = [0.0 for _ in range(self.vocab_size)]

    def snapshot(self):
        return (copy.deepcopy(self.embedding), copy.deepcopy(self.weight),
                copy.deepcopy(self.bias))

    def restore(self, snapshot):
        embedding, weight, bias = copy.deepcopy(snapshot)
        self.embedding = embedding
        self.weight = weight
        self.bias = bias
        return self

    def loss_and_gradients(self, pairs):
        total_loss = 0.0
        count = 0
        grad_embedding = [[0.0] * self.dim for _ in range(self.vocab_size)]
        grad_weight = [[0.0] * self.vocab_size for _ in range(self.dim)]
        grad_bias = [0.0] * self.vocab_size
        for input_id, target_id in pairs:
            input_id = int(input_id)
            target_id = int(target_id)
            hidden = self.embedding[input_id]
            logits = []
            for vocab_index in range(self.vocab_size):
                value = self.bias[vocab_index]
                for dim_index in range(self.dim):
                    value += hidden[dim_index] * self.weight[dim_index][vocab_index]
                logits.append(value)
            maximum = max(logits)
            exponentials = [math.exp(value - maximum) for value in logits]
            denominator = sum(exponentials)
            probabilities = [value / denominator for value in exponentials]
            probability = probabilities[target_id]
            total_loss += -math.log(max(probability, 1e-15))
            count += 1
            grad_logits = probabilities
            grad_logits[target_id] -= 1.0
            for dim_index in range(self.dim):
                row = grad_weight[dim_index]
                hidden_value = hidden[dim_index]
                gradient = 0.0
                for vocab_index in range(self.vocab_size):
                    g = grad_logits[vocab_index]
                    row[vocab_index] += hidden_value * g
                    gradient += self.weight[dim_index][vocab_index] * g
                grad_embedding[input_id][dim_index] += gradient
            for vocab_index in range(self.vocab_size):
                grad_bias[vocab_index] += grad_logits[vocab_index]
        if count == 0:
            raise ValueError("no supervised pairs supplied to tiny model")
        scale = 1.0 / count
        for row in grad_embedding:
            for index in range(self.dim):
                row[index] *= scale
        for row in grad_weight:
            for index in range(self.vocab_size):
                row[index] *= scale
        for index in range(self.vocab_size):
            grad_bias[index] *= scale
        return total_loss / count, (grad_embedding, grad_weight, grad_bias), count

    def apply_gradients(self, gradients, lr):
        grad_embedding, grad_weight, grad_bias = gradients
        for row, grow in zip(self.embedding, grad_embedding):
            for index in range(self.dim):
                row[index] -= lr * grow[index]
        for row, grow in zip(self.weight, grad_weight):
            for index in range(self.vocab_size):
                row[index] -= lr * grow[index]
        for index, value in enumerate(grad_bias):
            self.bias[index] -= lr * value

    def parameter_distance(self, snapshot):
        old_embedding, old_weight, old_bias = snapshot
        distance = 0.0
        for old_row, new_row in zip(old_embedding, self.embedding):
            for old, new in zip(old_row, new_row):
                distance += (new - old) ** 2
        for old_row, new_row in zip(old_weight, self.weight):
            for old, new in zip(old_row, new_row):
                distance += (new - old) ** 2
        for old, new in zip(old_bias, self.bias):
            distance += (new - old) ** 2
        return math.sqrt(distance)


def _gradient_norm(gradients):
    total = 0.0
    for part in gradients:
        if isinstance(part, list):
            for item in part:
                if isinstance(item, list):
                    for value in item:
                        total += value * value
                else:
                    total += item * item
    return math.sqrt(total)


def _smoke_pairs(examples, *, max_examples=4, max_supervised=16):
    pairs = []
    chosen = 0
    selected_examples = []
    for example in examples:
        supervised = []
        sequence = example["sequence_ids"]
        mask = example["loss_mask"]
        for index in range(1, len(sequence)):
            if mask[index] == 1:
                supervised.append((sequence[index - 1], sequence[index]))
                if len(supervised) >= max_supervised:
                    break
        if not supervised:
            continue
        pairs.extend(supervised)
        selected_examples.append(example)
        chosen += 1
        if chosen >= max_examples:
            break
    if not pairs:
        raise ValueError("no supervised pairs available for gradient smoke")
    return pairs, chosen, selected_examples


def consume_export_directory(directory, *, epochs=20, lr=0.1, seed=1234,
                             max_train_examples=4, max_supervised_tokens=16):
    """Read every split, verify token/mask invariants and run a tiny gradient step."""
    directory = Path(directory)
    manifest = parse((directory / "manifest.json").read_text(encoding="utf-8"))
    offline_path = directory / "offline_manifest.json"
    offline = parse(offline_path.read_text(encoding="utf-8")) if offline_path.exists() else {}
    tokenizer = OfflineByteTokenizer()
    all_examples = []
    split_stats = {}
    for split in ("train", "validation", "test"):
        rows = _parse_jsonl(directory / (split + ".jsonl"))
        examples = []
        for row in rows:
            metadata = _parse_metadata(row)
            if metadata.get("formal_export") is not False:
                raise ValueError("offline export row must keep formal_export=false")
            if metadata.get("training_eligible") is not False:
                raise ValueError("offline export row must keep training_eligible=false")
            example = build_chat_example(row, tokenizer)
            example["_split"] = split
            examples.append(example)
            all_examples.append(example)
        split_stats[split] = {
            "rows": len(rows),
            "tokens": sum(len(example["sequence_ids"]) for example in examples),
            "supervised_tokens": sum(example["supervised_token_count"] for example in examples),
            "fim_rows": sum(1 for example in examples if example["format"] == "fim"),
            "chat_rows": sum(1 for example in examples if example["format"] == "chat"),
        }
    if not all_examples:
        raise ValueError("offline export has no rows")
    train_examples = [example for example in all_examples if example["_split"] == "train"]
    # Use training rows first; if the deterministic split placed every FIM row
    # in validation/test, include one exported FIM row in this consumption
    # smoke so both templates are exercised.  This is a consumption check, not
    # a training/validation leakage decision.
    train_fim = [example for example in train_examples if example["format"] == "fim"]
    any_fim = [example for example in all_examples if example["format"] == "fim"]
    preferred_fim = train_fim[:1] or any_fim[:1]
    smoke_examples = preferred_fim + [example for example in (train_examples or all_examples)
                                      if example is not preferred_fim[0]
                                      ] if preferred_fim else (train_examples or all_examples)
    pairs, selected_count, selected_examples = _smoke_pairs(
        smoke_examples, max_examples=max_train_examples,
        max_supervised=max_supervised_tokens)
    model = TinyBigramModel(vocab_size=tokenizer.vocab_size, dim=6, seed=seed)
    initial_loss, gradients, pair_count = model.loss_and_gradients(pairs)
    initial_grad_norm = _gradient_norm(gradients)
    if not math.isfinite(initial_loss) or not math.isfinite(initial_grad_norm):
        raise ValueError("non-finite initial training loss or gradient")
    if initial_grad_norm <= 0.0:
        raise ValueError("zero initial gradient")
    snapshot = model.snapshot()
    accepted_steps = 0
    current_loss = initial_loss
    current_lr = float(lr)
    for _step in range(int(epochs)):
        loss, gradients, _count = model.loss_and_gradients(pairs)
        grad_norm = _gradient_norm(gradients)
        if not math.isfinite(loss) or not math.isfinite(grad_norm):
            raise ValueError("non-finite gradient during offline smoke")
        if grad_norm <= 0.0:
            break
        state = model.snapshot()
        trial_lr = current_lr
        accepted = False
        for _attempt in range(10):
            model.restore(state)
            model.apply_gradients(gradients, trial_lr)
            trial_loss, _trial_gradients, _trial_count = model.loss_and_gradients(pairs)
            if math.isfinite(trial_loss) and trial_loss <= loss + 1e-12:
                accepted = True
                current_loss = trial_loss
                current_lr = trial_lr
                accepted_steps += 1
                break
            trial_lr *= 0.5
        if not accepted:
            model.restore(state)
            break
        if current_lr < 1e-5:
            break
    final_loss, final_gradients, final_count = model.loss_and_gradients(pairs)
    final_grad_norm = _gradient_norm(final_gradients)
    parameter_delta = model.parameter_distance(snapshot)
    report = {
        "schema_version": CONSUMPTION_VERSION,
        "method": "pure-python-tiny-bigram-language-model",
        "torch_available": bool(importlib.util.find_spec("torch")),
        "network_calls": 0,
        "pretrained_downloads": 0,
        "manifest_mode": manifest.get("mode"),
        "formal_export": False,
        "training_eligible": False,
        "rows": len(all_examples),
        "splits": split_stats,
        "fim_rows": sum(1 for example in all_examples if example["format"] == "fim"),
        "chat_rows": sum(1 for example in all_examples if example["format"] == "chat"),
        "total_tokens": sum(len(example["sequence_ids"]) for example in all_examples),
        "total_supervised_tokens": sum(example["supervised_token_count"] for example in all_examples),
        "smoke_examples": selected_count,
        "smoke_formats": sorted({example.get("format") for example in selected_examples}),
        "smoke_sample_ids": [example.get("sample_id") for example in selected_examples],
        "smoke_sample_splits": [example.get("_split") for example in selected_examples],
        "smoke_supervised_pairs": pair_count,
        "epochs_requested": int(epochs),
        "steps_accepted": accepted_steps,
        "learning_rate": float(lr),
        "initial_loss": initial_loss,
        "final_loss": final_loss,
        "initial_gradient_norm": initial_grad_norm,
        "final_gradient_norm": final_grad_norm,
        "parameter_delta_norm": parameter_delta,
        "loss_finite": math.isfinite(final_loss),
        "gradient_nonzero": initial_grad_norm > 0.0,
        "parameters_updated": parameter_delta > 0.0,
        "loss_decreased": final_loss < initial_loss,
        "tokenizer": tokenizer.descriptor(),
        "template": template_descriptor(),
        "offline_manifest_formal_export": offline.get("formal_export") if offline else None,
        "sample_supervised_mask_checks": [
            {
                "sample_id": example.get("sample_id"),
                "format": example.get("format"),
                "supervised_token_count": example.get("supervised_token_count"),
                "supervised_positions": example.get("supervised_positions")[:8],
                "special_positions": example.get("special_positions"),
            }
            for example in all_examples[:8]
        ],
    }
    return report
