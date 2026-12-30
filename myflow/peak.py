"""What this machine reaches on one GPU: TFLOPS of a dense GEMM and TB/s of a read. A few seconds. python -m myflow.peak fp8|bf16|fp16"""
import json, statistics as st, sys


def main(dtype):
    import torch
    start, end = (torch.cuda.Event(enable_timing=True) for _ in range(2))
    arch = torch.cuda.get_device_properties(0).gcnArchName

    def us(fn, n=30):
        for _ in range(8):
            fn()
        out = []
        for _ in range(n):
            start.record(); fn(); end.record(); end.synchronize(); out.append(start.elapsed_time(end) * 1e3)
        return st.median(out)
    best, M = 0.0, 8192
    for N, K in ((8192, 8192), (6144, 7168)):
        if dtype == "fp8":
            f8 = torch.float8_e4m3fnuz if "gfx94" in arch else torch.float8_e4m3fn
            x, w, one = torch.randn(M, K, device="cuda").to(f8), torch.randn(N, K, device="cuda").to(f8).t(), torch.ones((), device="cuda")
            fn = lambda: torch._scaled_mm(x, w, scale_a=one, scale_b=one, out_dtype=torch.bfloat16)
        else:
            t = {"bf16": torch.bfloat16, "fp16": torch.float16, "fp32": torch.float32}[dtype]
            x, w = torch.randn(M, K, device="cuda", dtype=t), torch.randn(K, N, device="cuda", dtype=t)
            fn = lambda: torch.mm(x, w)
        best = max(best, 2 * M * N * K / us(fn) / 1e6)
    del x, w
    src = torch.randn(1 << 30, device="cuda")
    print("PEAK " + json.dumps({"tflops": round(best, 1), "tbps": round(src.numel() * 4 / us(src.sum) / 1e6, 2), "arch": arch, "dtype": dtype}))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "fp8")
