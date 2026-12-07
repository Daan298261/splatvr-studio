"""Independent CPU-offloaded SDPA implementation of the pinned Map v2 cache interface.

No restricted upstream source is redistributed. One model stream is process-local.
"""

from __future__ import annotations

from collections import deque
from typing import Any

from .lingbot_v2 import cache_patch_indices


def cuda_attention(torch: Any, q: Any, k: Any, v: Any) -> Any:
    """Require a fused kernel to avoid quadratic memory use on a math fallback."""
    with torch.nn.attention.sdpa_kernel(
        [
            torch.nn.attention.SDPBackend.FLASH_ATTENTION,
            torch.nn.attention.SDPBackend.EFFICIENT_ATTENTION,
        ]
    ):
        return torch.nn.functional.scaled_dot_product_attention(q, k, v)


def probe_cuda_attention(torch: Any) -> None:
    """Make an actual BF16 fused CUDA call before marking the installer ready."""
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("LingBot-Map v2 requires a BF16-capable CUDA GPU.")
    query = torch.zeros((1, 16, 16, 64), device="cuda", dtype=torch.bfloat16)
    cuda_attention(torch, query, query, query)
    torch.cuda.synchronize()


def make_paged_cache(torch: Any) -> Any:
    """Use the host's PyTorch SDPA, not a Linux FlashInfer kernel or a runtime fetch."""

    class SDPACache:
        def __init__(
            self,
            *,
            layers: int,
            heads: int,
            dim: int,
            patches: int,
            special: int = 5,
            scale: int = 8,
            window: int = 64,
            capacity: int = 1024,
            device: Any = "cuda",
            dtype: Any = None,
            offload_kv: bool = True,
        ) -> None:
            self.dtype = torch.bfloat16 if dtype is None else dtype
            self.device = torch.device(device)
            self.storage = "cpu" if offload_kv else self.device
            self.layers, self.special, self.scale, self.window = layers, special, scale, window
            self.capacity, self.count = capacity, 0
            self.frame_shape = (patches + special, heads, dim)
            self.patches: list[dict[int, Any]] = [{} for _ in range(layers)]
            self.specials: list[deque[Any]] = [deque() for _ in range(layers)]
            self.pending: dict[int, tuple[Any, Any]] | None = None

        def begin(self) -> None:
            if self.pending is not None or self.count >= self.capacity:
                raise RuntimeError("Cannot begin another LingBot v2 cache frame.")
            self.pending = {}

        def write(self, layer: int, key: Any, value: Any) -> None:
            if self.pending is None or layer in self.pending:
                raise RuntimeError("Invalid LingBot v2 cache write.")
            if any(x.dtype != self.dtype or x.shape != self.frame_shape for x in (key, value)):
                raise ValueError("Unexpected LingBot v2 K/V tensor precision or dimensions.")
            self.pending[layer] = key, value

        def run(self, layer: int, query: Any) -> Any:
            if self.pending is None or layer not in self.pending:
                raise RuntimeError("LingBot v2 cache queried before write.")
            if query.dtype != self.dtype or query.shape != self.frame_shape:
                raise ValueError("Unexpected LingBot v2 query precision or dimensions.")
            # K/V are already rotary-positioned; SDPA needs no additional position encoding.
            indices = cache_patch_indices(self.count, self.scale, self.window)
            history = self.patches[layer]
            key, value = self.pending[layer]
            frame = torch.stack((key, value))
            past = [history[index] for index in indices[:-1]]
            items = [*past, *self.specials[layer]]
            if items:
                # Coalesce host transfers once per layer, rather than one copy per frame.
                old = torch.cat(items, dim=1).to(self.device)
                cache = torch.cat((old, frame), dim=1)
            else:
                cache = frame
            q = query.transpose(0, 1).unsqueeze(0).contiguous()
            k = cache[0].transpose(0, 1).unsqueeze(0).contiguous()
            v = cache[1].transpose(0, 1).unsqueeze(0).contiguous()
            # Preserve query semantics: this frame attends to all admitted context. Restrict
            # to fused kernels on CUDA to avoid oversized quadratic math buffers on fallbacks.
            if self.device.type == "cuda":
                output = cuda_attention(torch, q, k, v)
            else:
                output = torch.nn.functional.scaled_dot_product_attention(q, k, v)
            return output[0].transpose(0, 1).contiguous()

        def commit(self) -> None:
            if self.pending is None or len(self.pending) != self.layers:
                raise RuntimeError("Cannot commit an incomplete LingBot v2 cache frame.")
            keep = set(cache_patch_indices(self.count, self.scale, self.window))
            # Stage transfers before changing the committed clock or evicting any history.
            staged = [
                torch.stack(self.pending[index]).to(self.storage, copy=True)
                for index in range(self.layers)
            ]
            for index, frame in enumerate(staged):
                self.specials[index].append(frame[:, : self.special].clone())
                bucket = self.patches[index]
                bucket[self.count] = frame[:, self.special :]
                for evicted in tuple(bucket.keys() - keep):
                    del bucket[evicted]
            self.count += 1
            self.pending = None

        def rollback(self) -> None:
            self.pending = None

    return SDPACache
