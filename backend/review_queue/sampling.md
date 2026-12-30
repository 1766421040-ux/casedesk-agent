# 只有八个复核名额

81 张工单没有进入审批队列，其中 33 张确实应当立项。按[新编题的两次判断](data/capacity.json)排序，第一档有 16 张，其中 14 张是漏单。随机看这一档的 8 张，平均能查出 7 张。把抽中的比例直接乘回 81，平均会报出 70.875 张，比实际多 37.875 张。

客服希望当班多找回几张漏单。负责人还想知道这一批总共漏了多少张。第二个问题需要让低优先级的工单也有机会被抽到。

## 从留言生成清单

在 `backend` 目录运行。输入一行一张工单，示例中第 3、4、5 行已经有审批，全部交给主管，不占额外名额。此处用两张额外名额演示，其中一张留作随机抽查。

```bash
python -m review_queue.audit --rules --slots 2 --reserve 1 --seed 42 < review_queue/example.jsonl > /tmp/draw.json
cat /tmp/draw.json
```

`supervisor`、`focus`、`random` 分别记录主管必看、优先抽查和随机抽查的行号，从 1 开始。`tiers` 按原顺序保留每行档位，已有审批记为 `null`。模型无法处理复合金额或候选过多时记为 `-1`，先进入优先抽查。档位决定先后，不代表客户已授权。抽样不会提交、撤销或批准申请。输入同一工单两次会占用两个位置，使用前应先按工单去重并固定文件行序。

留空 `--seed` 时程序生成种子并写入结果。复查时使用同一份清单、同一 Python 版本。不要根据查出的漏单数反复挑种子。若名额超过未建审批的数量，就全部检查。

上面的例子在 Python 3.12 里优先抽中第 2 行，随机抽中第 1 行。查看原话后，按“客户是否明确要求现在新建申请”标成 `true` 或 `false`，键为原文件行号。先核对自己的抽查清单再填写。真实工单应由业务人员提供判断。

```bash
printf '%s\n' '{"2":true,"1":false}' > /tmp/judgments.json
python -m review_queue.sampling /tmp/draw.json /tmp/judgments.json
```

程序按清单里的档位和种子重建抽样，检查标签是否恰好覆盖两个抽查组。示例中找到一张，`estimatedTotal` 给出分数 `[1,1]`，即估计共一张。`possibleTotal` 是 `[1,2]`，表示没看的最后一张也可能是漏单。这是由已知标签限定的范围，没有置信水平。若只按优先级查一部分，程序保留这个范围，把点估计留空。若已普查，直接报告实际张数。

## 从抽查结果估算整批漏单数

先从未建审批的 $N$ 张中按档位取 $f$ 张。同档随机打散，不看答案。核实这部分有 $a$ 张漏单。再从剩余 $M=N-f$ 张中不放回等概率抽 $r$ 张，查到 $b$ 张。随机部分覆盖**全部余下的工单**，包括第一档未抽中的那些。

设整批实际漏单数为 $T$。固定先查的那一组后，余下 $T-a$ 张漏单被随机抽到的概率都是 $r/M$。所以在 $r>0$ 时，

$$
\mathbb{E}(b\mid\text{先查的工单})=\frac{r(T-a)}{M},
\qquad \widehat T=a+\frac{M}{r}b.
$$

优先抽中的部分按实际张数计，只有后面的随机样本需要放大。推导假定先查的集合在随机抽样之前就已固定，所有抽中工单都正确复核。选择性跳过难题、人工误标或用这批工单推测下个月的业务情况，都不在这个保证内。

## 多留几个随机名额会怎样

固定上面的 81 张和 8 个额外名额。下表用全部参考标签计算所有抽样结果的平均表现，含同档打散的影响。偏差与均方根误差都按张数计。

| 随机名额 | 预计找到 | 直接按抽中比例外推的偏差 | 加权后估计总数的均方根误差 |
|---:|---:|---:|---:|
| 0 | 7.00 | +37.88 | 未报告 |
| 2 | 5.99 | +27.65 | 25.43 |
| 4 | 5.03 | +17.95 | 18.34 |
| 6 | 4.12 | +8.75 | 15.26 |
| 8 | 3.26 | 0 | 13.44 |

```bash
python -m review_queue mixed
python -m review_queue.sampling_metrics --split challenge --policy double-4
python -m review_queue.sampling_metrics --split mixed --policy rules
```

[计算程序](sampling_metrics.py)先求优先抽查命中数 $A$ 的均值和方差。只有最后一档可能没查完，这一档的命中数服从超几何分布。令 $u=T-\mathbb E(A)$。当 $0<r<M$ 时，对每种优先抽查结果计算剩下部分的抽样方差，再取平均，得到

$$
\mathbb E[(\widehat T-T)^2]=\frac{M-r}{r(M-1)}
\left[u(M-u)-\operatorname{Var}(A)\right].
$$

上式右侧依赖已知的全批标签，用来离线比较方案。线上只有一次抽查的标签时，不能把上表的数当成当班误差条。[测试](../tests/test_sampling.py)在五张工单的全部真假组合下枚举两轮抽样，与公式逐项比对。

[Langfuse 复核队列](https://langfuse.com/docs/evaluation/evaluation-methods/annotation-queues)提供人工打分入口。[Active Testing](https://proceedings.mlr.press/v139/kossen21a.html)讨论主动挑选样本造成的评估偏差。这里固定一种简单的分配方式，先查一批，再用[简单随机抽样的总量估计](https://dickbrus.github.io/SpatialSamplingwithR/STSI.html)处理余下工单，没有训练选样模型。
