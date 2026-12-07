"""Exercise cache transactions and SDPA tensor contracts without a GPU or Torch wheel."""

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from splatvr_studio.lingbot_v2_attention import make_paged_cache, probe_cuda_attention


class Tensor:
    def __init__(self, value: Any) -> None:
        self.value = np.asarray(value)
        self.shape = self.value.shape
        self.dtype = self.value.dtype

    def transpose(self, a: int, b: int) -> "Tensor":
        return Tensor(self.value.swapaxes(a, b))

    def unsqueeze(self, at: int) -> "Tensor":
        return Tensor(np.expand_dims(self.value, at))

    def contiguous(self) -> "Tensor":
        return Tensor(np.ascontiguousarray(self.value))

    def to(self, target: object, *, copy: bool = False) -> "Tensor":
        assert target is not None
        return self.clone() if copy else self

    def clone(self) -> "Tensor":
        return Tensor(self.value.copy())

    def __getitem__(self, item: Any) -> "Tensor":
        return Tensor(self.value[item])


class TorchBoundary:
    bfloat16 = np.float32

    def __init__(self, cuda: bool = True, bf16: bool = True) -> None:
        self.events: list[str] = []
        self.cuda = SimpleNamespace(
            is_available=lambda: cuda,
            is_bf16_supported=lambda: bf16,
            synchronize=lambda: self.events.append("synchronized"),
        )
        self.nn = SimpleNamespace(
            attention=SimpleNamespace(
                sdpa_kernel=self.kernel,
                SDPBackend=SimpleNamespace(
                    FLASH_ATTENTION="flash", EFFICIENT_ATTENTION="efficient"
                ),
            ),
            functional=SimpleNamespace(scaled_dot_product_attention=self.attention),
        )

    @staticmethod
    def device(name: str) -> SimpleNamespace:
        return SimpleNamespace(type=name)

    @staticmethod
    def zeros(shape: tuple[int, ...], device: str, dtype: Any) -> Tensor:
        assert device == "cuda"
        return Tensor(np.zeros(shape, dtype=dtype))

    @staticmethod
    def stack(items: Any) -> Tensor:
        return Tensor(np.stack([t.value for t in items]))

    @staticmethod
    def cat(items: Any, *, dim: int) -> Tensor:
        return Tensor(np.concatenate([t.value for t in items], axis=dim))

    @contextmanager
    def kernel(self, backends: list[str]) -> Iterator[None]:
        assert backends == ["flash", "efficient"]
        self.events.append("fused")
        yield

    def attention(self, q: Tensor, k: Tensor, v: Tensor) -> Tensor:
        self.events.append("attention")
        assert q.shape[0] == k.shape[0] == 1
        assert k.shape == v.shape
        # The tests use zero queries, so exact SDPA is the mean of selected V tokens.
        assert not np.any(q.value)
        return Tensor(np.broadcast_to(np.mean(v.value, axis=-2, keepdims=True), q.shape))


@pytest.mark.parametrize("device", ["cpu", "cuda"])
def test_cache_keeps_only_admitted_patches_but_all_specials(device: str) -> None:
    torch = TorchBoundary()
    cache = make_paged_cache(torch)(
        layers=1,
        heads=2,
        dim=2,
        patches=2,
        special=1,
        scale=1,
        window=2,
        device=device,
        offload_kv=device == "cuda",
    )
    query = Tensor(np.zeros((3, 2, 2), dtype=np.float32))
    for index in range(7):
        tokens = np.broadcast_to(
            np.array([100 + index, index, 2 * index])[:, None, None], query.shape
        )
        value = Tensor(tokens.astype(np.float32))
        cache.begin()
        cache.write(0, query, value)
        patches = sorted({0, max(0, index - 1), index})
        expected = np.mean(
            [100 + j for j in range(index + 1)] + [k * j for j in patches for k in (1, 2)]
        )
        np.testing.assert_allclose(cache.run(0, query).value, expected, rtol=1e-6)
        cache.commit()
    assert set(cache.patches[0]) == {0, 5, 6}
    assert len(cache.specials[0]) == 7
    assert torch.events.count("fused") == (7 if device == "cuda" else 0)


def test_partial_or_invalid_cache_transactions_cannot_advance() -> None:
    cache = make_paged_cache(TorchBoundary())(
        layers=2,
        heads=1,
        dim=1,
        patches=1,
        special=1,
        capacity=1,
        device="cpu",
        dtype=np.dtype(np.float64),
    )
    good = Tensor(np.zeros((2, 1, 1)))
    wrong_precision = Tensor(good.value.astype(np.float32))
    wrong_shape = Tensor(np.zeros((1, 1, 1)))
    with pytest.raises(RuntimeError, match="before write"):
        cache.run(0, good)
    with pytest.raises(RuntimeError, match="incomplete"):
        cache.commit()
    with pytest.raises(RuntimeError, match="Invalid"):
        cache.write(0, good, good)
    cache.begin()
    with pytest.raises(RuntimeError, match="Cannot begin"):
        cache.begin()
    for bad in (wrong_precision, wrong_shape):
        with pytest.raises(ValueError, match="K/V"):
            cache.write(0, good, bad)
    cache.write(0, good, good)
    with pytest.raises(RuntimeError, match="Invalid"):
        cache.write(0, good, good)
    for bad in (wrong_precision, wrong_shape):
        with pytest.raises(ValueError, match="query"):
            cache.run(0, bad)
    with pytest.raises(RuntimeError, match="incomplete"):
        cache.commit()
    cache.rollback()
    assert cache.count == 0 and not cache.patches[0]
    cache.begin()
    for layer in (0, 1):
        cache.write(layer, good, good)
    cache.commit()
    assert cache.count == 1 and all(len(slot) == 1 for slot in cache.specials)
    with pytest.raises(RuntimeError, match="Cannot begin"):
        cache.begin()


def test_probe_requires_cuda_bf16_and_synchronizes() -> None:
    for torch in (TorchBoundary(cuda=False), TorchBoundary(bf16=False)):
        with pytest.raises(RuntimeError, match="BF16-capable"):
            probe_cuda_attention(torch)
        assert not torch.events
    torch = TorchBoundary()
    probe_cuda_attention(torch)
    assert torch.events == ["fused", "attention", "synchronized"]
