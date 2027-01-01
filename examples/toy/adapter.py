"""How mf measures the toy: no GPU, so the wall clock times the calls and work() says what the launches read."""
from myflow.adapter import Adapter, serve


class Toy(Adapter):
    cpu = True

    def setup(self):
        import kernel
        self.kernel = kernel

    def need(self, case):
        rows = int(case)
        return {"bytes": 300e6, "flops": 1e9 * rows}

    def case(self, case):
        self.rows = int(case)

    def call(self, i):
        return self.kernel.layer(self.rows)

    def right(self, outputs):
        want = [self.rows * k for k in range(4)]
        return outputs[0] == want, f"最大误差 {max(abs(a - b) for a, b in zip(outputs[0], want))}"

    def hook(self, around):
        launch = self.kernel.launch
        self.kernel.launch = lambda name, us: around(lambda: launch(name, us), name)

    def setting(self, text):
        self.kernel.TIMES_READ = int(text or 2)

    def work(self):
        return [("gemm", 300e6 * self.kernel.TIMES_READ, 1e9 * self.rows), ("sum", 0, 0)]


serve(Toy)
