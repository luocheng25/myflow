"""Every new GPU buffer at the end of memory of its own, with nothing mapped behind it: an access past its end is a memory fault that names the kernel.
Where buffers lie side by side it reads the neighbour, and nothing shows it until a buffer happens to be the last one."""
import os

MB = 1 << 20


def on():
    """Before torch gets any memory. 32 MB at least, and never split: a smaller buffer would share its memory with others."""
    os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "max_split_size_mb:31"
    import torch
    empty, clone, new_empty = torch.empty, torch.Tensor.clone, torch.Tensor.new_empty

    def at_end(shape, dtype, device):
        size = torch.Size(shape).numel() * empty(0, dtype=dtype).element_size()
        if not size:
            return empty(shape, dtype=dtype, device=device)
        whole = max(32 * MB, -(-size // (2 * MB)) * 2 * MB)
        return empty(whole, dtype=torch.uint8, device=device)[whole - size :].view(dtype).view(shape)

    def shape_of(a):
        return tuple(a[0]) if len(a) == 1 and not isinstance(a[0], int) else a

    def made(f, zero):
        def new(*a, **kw):
            if kw.get("device") is None or torch.device(kw["device"]).type != "cuda" or set(kw) - {"device", "dtype"}:
                return f(*a, **kw)
            t = at_end(shape_of(a), kw.get("dtype") or torch.get_default_dtype(), kw["device"])
            return t.zero_() if zero else t
        return new

    def copied(t, **kw):
        return at_end(t.shape, t.dtype, t.device).copy_(t) if t.is_cuda and t.is_contiguous() and not (kw or t.requires_grad) else clone(t, **kw)

    def like(t, *a, **kw):
        return new_empty(t, *a, **kw) if kw or not t.is_cuda else at_end(shape_of(a), t.dtype, t.device)
    torch.empty, torch.zeros, torch.Tensor.clone, torch.Tensor.new_empty = made(empty, False), made(torch.zeros, True), copied, like
