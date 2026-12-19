"""Small offline CPU encoder. Only the monitor loads the model."""

from functools import lru_cache

from .model_files import COMMIT, FILES, directory, verified

ENCODER = f"{COMMIT}-mean256-32-v1"
DIM = 384


class Encoder:
    def __init__(self):
        import onnxruntime as rt
        from tokenizers import Tokenizer

        rt.disable_telemetry_events()
        for name, sha in FILES.items():
            if not verified(directory() / name, sha):
                raise RuntimeError("Run python -m paperzilla_lite.model_files before starting Lite")
        self.tokenizer = Tokenizer.from_file(str(directory() / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256, stride=32)
        opts = rt.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        self.model = rt.InferenceSession(
            str(directory() / "onnx/model_qint8_arm64.onnx"),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )

    def batch(self, pieces):
        import numpy as np

        ids = np.zeros((len(pieces), max(map(len, pieces))), dtype=np.int64)
        mask = np.zeros_like(ids)
        for i, words in enumerate(pieces):
            ids[i, : len(words)] = words
            mask[i, : len(words)] = 1
        states = self.model.run(
            None, dict(input_ids=ids, attention_mask=mask, token_type_ids=np.zeros_like(ids))
        )[0]
        means = (states * mask[:, :, None]).sum(1) / mask.sum(1, keepdims=True)
        return (means / np.maximum(np.linalg.norm(means, axis=1, keepdims=True), 1e-12)).astype(
            "<f4"
        )

    def encode(self, texts):
        import numpy as np

        pieces = []
        endpoints = []
        for text in texts:
            first = self.tokenizer.encode(text)
            pieces.extend(chunk.ids for chunk in [first, *first.overflowing])
            endpoints.append(len(pieces))
        vectors = np.concatenate([self.batch(pieces[i : i + 8]) for i in range(0, len(pieces), 8)])
        return np.split(vectors, endpoints[:-1])


@lru_cache(maxsize=1)
def encoder():
    return Encoder()


def similarities(store, rows, interests):
    """Use the best matching passage for each paper across all interests."""
    import numpy as np

    vectors = {}
    with store.db() as db:
        for i in range(0, len(rows), 400):
            keys = [r["id"] for r in rows[i : i + 400]]
            marks = ",".join("?" for _ in keys)
            for key, blob in db.execute(
                f"SELECT id,embedding FROM vectors WHERE encoder=? AND id IN ({marks})",
                [ENCODER, *keys],
            ):
                vectors[key] = np.frombuffer(blob, dtype="<f4").reshape(-1, DIM)

    missing = [r for r in rows if r["id"] not in vectors]
    for i in range(0, len(missing), 64):
        group = missing[i : i + 64]
        new = encoder().encode([r["title"] + "\n" + r["abstract"] for r in group])
        updates = {r["id"]: v for r, v in zip(group, new, strict=True)}
        with store.db(True) as db:
            db.executemany(
                "INSERT OR REPLACE INTO vectors VALUES (?,?,?)",
                [(k, ENCODER, v.tobytes()) for k, v in updates.items()],
            )
        vectors.update(updates)
    query = np.concatenate(encoder().encode(interests))
    return {r["id"]: float((vectors[r["id"]] @ query.T).max()) for r in rows}
