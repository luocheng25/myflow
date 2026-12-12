---
name: quant-reference-models-dispatched-semantics
kind: technique
summary: 算子换了中间量化点而参考仍按旧点量化时，最大误差判分会把任何别的量化点都判到约 3%（连不量化也是）；参考按派发语义建模、判分读算子登记的语义，容差不变，另加相对 f32 真值的精度守护
applies: myflow 任务的精度参考（torch fp32 参考 + max|out-ref|/max|ref| 判分、容差 4.5%），带中间量化的 GEMM 链（MoE A8W4 / FP8 等），参考与 bench 共用的单一测试文件
confidence: high
evidence: task mega-tp-v41-tp4 M13a（8a5ec35522）：H 切档 kernel 自 M6 起 1×128 组量化，pytest 用例经 _mid 换了参考而 bench 区仍按行，11 组种子 4096 err 4.00–4.53%（只有随机种子 1527905550 超 4.5%，prep 被拒；mf try 固定种子 0 为 4.10% 看不出），bench 参考按路径改为 1×128 后 3.45–3.96%、全部种子过；task moe-a8w4-glue R2：L5（16 通道组）/ L6（bf16）对按行参考 err 最大 3.88% / 4.04%，CPU / GPU 模型里不量化的 f32 对参考 2.7–3.3%；M32a（b4e827ff5）reference 加 mid_quant、判分读 moe_a8w4.last_mid_quant 后，bf16 路径 err 回到 0.67–1.65%，精度守护 bf16 / 按行 rms 比 1.002–1.003；重新冻结 b4e827ff54；M32 复核 1.023×
source: moe-a8w4-glue 2026-12-02；mega-tp-v41-tp4 2026-12-12
---
**场景**：kernel 把中间结果的量化点挪了（先舍入到 bf16 再按行、按组量化等），精度参考仍按原来的量化点量化。

**做法**：
- 先量“语义差”：同一个 torch 模型里比较不量化、旧语义、新语义三者相对 f32 真值的误差。旧参考自己离真值约 3%；
  最大误差指标看单个元素，量化点一变就差半个 FP8 ulp，所以任何别的量化点（哪怕更准）对旧参考都在 2.7–4%，贴住容差。
- 参考加语义参数（row / bf16 / none …）；算子每次调用登记实际语义（模块属性，如 last_mid_quant），判分在调用之后读取，
  读不到时用旧语义，旧代码上判分逐位不变。不在测试里复刻分派规则；整层等只支持旧语义的参考读到新语义直接报错。
- 容差不变；另加只用 torch 的精度守护：新语义相对 f32 真值的 rms 不超过旧语义的 1.05×（按实测定阈值）。
- 参考 / check 若被 bench 区域调用，就算 bench，复核改不了：在上一里程碑上提交 bench → `mf freeze --base` 重新冻结
  （基线随之变成当前代码，目标按新基线重设，需用户批准）→ 不带 lane 的维护里程碑收尾 → 再做性能里程碑。
- 维护里程碑的复核用新用例文件在下一个候选代码上预检（见 dispatch-pins-block-next-milestone），性能里程碑的集成 lane
  从维护里程碑的收尾提交出发（见 mf-lane-merge-after-squashed-milestone）。

- 用例与 bench 区要一起改：只改了用例的参考而 bench 区（判分也在 bench 里）没改时，固定种子的 mf try 一直能过，
  随机种子的 verify 才在最大误差最贴线的那档撞上（mega-tp-v41-tp4 M13 的第一次 prep）。改量化点时把 bench 的参考一并改，
  并用多组种子扫一遍最大误差（tools/seed_err.sh 的做法）。

**怎么验证**：旧代码上新旧参考对同一输出逐位相同；新路径按新参考判分误差回到 1% 级；精度守护在两种语义上都过。
