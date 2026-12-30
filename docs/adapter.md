# 适配脚本

`adapter.py` 告诉 mf 怎么建、怎么调用被测代码，以及它至少要做多少事。计时、计数、比较都由 mf 做。mf 给每个版本的每张卡各起一个进程，工作目录和 `PYTHONPATH` 的第一项是那个版本的代码。

```python
from myflow.adapter import Adapter, serve

class Layer(Adapter):
    sets = 4                       # 几组输入轮着用（不同的随机路由、种子）
    def setup(self): ...           # 建层、随机权重。各版本同时做，所以这里不要调用被测代码
    def need(self, case): ...      # {"bytes": …, "flops": …, "link_us": …}：一张卡至少要读、要算、一条链路至少要传多久
    def case(self, case): ...      # 造好一个 case 的全部输入
    def call(self, i): ...         # 第 i % sets 组输入调用一次，返回输出；只管下发，不用等 GPU
    def right(self, outputs): ...  # (对不对, "最大误差 0.3%")：各组输出和独立的参考实现比
    def hook(self, around): ...    # 让每次启动 kernel 都经过 around(启动函数, 名字)

serve(Layer)
```

`self.rank`、`self.world`、`self.device` 已经设好；多于一张卡时 `torch.distributed`（nccl）在 `setup` 之前已经初始化。

## 每个方法要注意什么
- **need**：只做算术，不碰 GPU，不看代码实际怎么做。每份数据只算读一遍，不算 padding；权重按存储格式算（FP4 是半字节）；只写不读的不算。它是参考时间的依据，写错了整张表都错。`link_us` 只有跨卡时要。
- **case**：输入用随机数；全 1 的数据功耗低、时钟高，测出来偏快。
- **between**（可选）：每次调用之前做什么。默认让各卡同时开始。调用之间数据会留在缓存里、而真实使用时不会的，在这里写一大块显存把缓存冲掉。
- **right**：参考用 FP32 直接算。允许的误差沿用仓库测试里的。
- **hook**：换掉代码里启动 kernel 的那个函数即可，例如
  `launch = lib.launch; lib.launch = lambda k, *a: around(lambda: launch(k, *a), k.name)`。没有它也能用，只是一次调用算一个 kernel，分不出 GEMM 以外的部分。
- **work**（可选）：没有硬件计数器的机器上，自己给出每个 kernel 读的字节和 FLOPs。

## task.json
| 字段 | |
|---|---|
| `goal` | 一句话目标 |
| `repo` | 被改的 git 仓库 |
| `cases` | case 名字的列表，从小到大，覆盖每条代码路径；分档的边界两侧都要有 |
| `scope` | 能改哪些文件，如 `["aiter/ops/flydsl/*"]`，`*` 也匹配 `/` |
| `gpus` | 几张卡，默认 1 |
| `dtype` | 乘法的类型：`fp8` `bf16` `fp16`，用来测这台机器的算力上限，默认 `fp8` |
| `target` | `enough`（过线就停，默认）、`best`（省不出 3% 才停），或具体数字 |
| `env`、`python` | 先 source 的脚本、用哪个 python |
| `avoid` | 不能做的事，写给人和 agent 看 |
| `tests`、`push` | 推送前跑的测试、推到哪（`"origin 分支"`）；不写就不推 |

## 常见问题
- **卡死或慢几十倍**：每张卡同时能跑 24 个计算队列，几个版本加起来超了就会轮转。mf 会数，超了报错或自动分批。
- **报错**：信息里有出错的卡、traceback 和日志位置（`.mf/runs/…`）。
- **某个 case 总是看不清**：GPU 在两种时钟状态之间跳。mf 会测满 8 轮再下结论。
