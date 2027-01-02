# 适配脚本

`adapter.py` 告诉 mf 怎么建、怎么调用被测代码，以及它至少要做多少事。计时、计数、比较都由 mf 做。mf 给每个版本的每张卡各起一个进程，工作目录和 `PYTHONPATH` 的第一项是那个版本的代码。

```python
from myflow.adapter import Adapter, serve

class Layer(Adapter):
    sets = 4                       # 几组输入轮着用（不同的随机路由、种子）；最好每组有自己的权重
    def setup(self): ...           # 建层、随机权重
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
- **守着其他模型**：共用同一份代码的模型也放进 `cases`（名字带前缀，如 `flash:2048`），`setup` 里把它们的层也建好，`case` 按名字切换，`need` 返回 `{}`；用不到的卡 `call` 直接返回。它们不进诊断表，但 `mf final` 会查对错和有没有变慢。
- **case**：输入用随机数；全 1 的数据功耗低、时钟高，测出来偏快。
- **between**（可选）：每次调用之前做什么，不计时。默认先读 512 MB 冲掉缓存，再让各卡同时开始，一般不用改。
- **sets**：真实模型里两次调用之间隔着别的层，权重是冷的。最准的测法是建 `sets` 层，各有自己的权重，`call(i)` 用第 `i % sets` 层。只建一层也行，默认的冲缓存能让小 batch 的误差在 4 个百分点以内。不要用写显存的办法冲，见 [flush-by-writing-skews-timing](../knowledge/cards/flush-by-writing-skews-timing.md)。
- **right**：参考用 FP32 直接算。允许的误差沿用仓库测试里的。
- **hook**：换掉代码里启动 kernel 的那个函数即可，例如
  `launch = lib.launch; lib.launch = lambda k, *a: around(lambda: launch(k, *a), k.name)`。没有它也能用，只是一次调用算一个 kernel，分不出 GEMM 以外的部分。
- **exact**（可选）：同样的输入本来就可能算出不同的位（浮点原子累加）时设为 `False`，否则会被当成竞争错误。
- **setting**（可选，`mf scan` 要）：把已经建好的层换成另一组现成的数字（表里的一行、tile、某个常量），空字符串换回原来的。命令行里写什么格式由你定，例如 `Stream(32, rxcd=4)`。
  这时环境变量 `MF_SCAN` 是 1，缓冲区要按最大的需要建。例子：[examples/toy](../examples/toy/adapter.py)。
- **work**（可选）：没有硬件计数器的机器上，自己给出每个 kernel 读的字节和 FLOPs。

**主机时间**：mf 同时量主机下发一次调用要多久。它和 GPU 时间差不多或更长时会提示：不用 graph、一层接一层调用时，GPU 要等主机，改 kernel 没用，要减少下发的开销。

## task.json
| 字段 | |
|---|---|
| `goal` | 一句话目标 |
| `repo` | 被改的 git 仓库 |
| `cases` | case 名字的列表，从小到大，覆盖每条代码路径；分档的边界两侧都要有 |
| `scope` | 能改哪些文件，如 `["aiter/ops/flydsl/*"]`，`*` 也匹配 `/` |
| `show` | 给用户的表里列哪些尺寸，10–25 个；不写就是 2 的幂。全部尺寸在 `history.md` |
| `gpus` | 几张卡，默认 1 |
| `dtype` | 乘法的类型：`fp8` `bf16` `fp16`，用来测这台机器的算力上限，默认 `fp8` |
| `target` | `enough`（过线就停，默认）、`best`（省不出 3% 才停），或具体数字 |
| `env`、`python` | 先 source 的脚本、用哪个 python |
| `avoid` | 不能做的事，写给人和 agent 看 |
| `tests`、`push` | `mf final` 跑的仓库测试（超过 1 小时当作卡死，停掉）；推到哪（`"origin 分支"`），不写就不推 |

## 常见问题
- **卡死或慢几十倍**：每张卡同时能跑 24 个计算队列，几个版本加起来超了就会轮转。mf 会数，超了报错或自动分批。
- **报错**：信息里有出错的卡、traceback 和日志位置（`.mf/runs/…`）。
- **某个 case 总是看不清**：GPU 在两种时钟状态之间跳。mf 会测满 8 轮再下结论。
- **输出偶尔错**：检查时会连续调用（`mf run` 约 2 秒，`mf final` 约 10 秒）逐次比对。偶发的竞争只有这样才看得到，次数越多越可靠。
- **`mf final` 先查两件平时测不到的事**：每块新建的显存都贴着自己那一段的末尾放，后面没有映射，读写过界立刻报「Memory Fault Error」和 kernel 名；尺寸打乱顺序再跑一遍，输出要和第一遍一样，抓上一次调用留下来的东西。
  平时缓冲挨着放，过界读到的是邻居，输出照样对，要等哪天它正好在末尾才崩。
