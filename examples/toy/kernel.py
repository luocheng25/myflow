"""A stand-in for GPU code: a "GEMM" that reads its weights twice, then a "sum". A launch keeps the CPU busy for its time."""
import time

TIMES_READ = 2


def launch(name, us):
    end = time.perf_counter() + us / 1e6
    while time.perf_counter() < end:
        pass


def layer(rows):
    launch("gemm", 300 * TIMES_READ + rows)
    launch("sum", 100)
    return [rows * k for k in range(4)]
