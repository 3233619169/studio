# -*- coding: utf-8 -*-
"""跨模块硬阈值唯一真源（叶子模块，不 import 任何 studio_core 模块）。

为什么单独一层：`prompt_rules` / `shot_planner` / `storyboard_compiler` 是 Web 启动与
编译必经路径，它们只需要几个数字，却曾顶层 import `check_h3` / `quality_score`，
把整条门禁图拉进 API 进程。阈值放这里后：

    limits（叶子）
      ↑ check_h3 / check_script / quality_score（门禁侧 re-export，保持旧名）
      ↑ shot_planner / prompt_rules / storyboard_compiler（产品侧只读数字）

数值真源仍在官方协议与各自文档；改这里必须同步改 `references/h3-video-prompt.md`
§六硬约束表（pytest 契约测试逐条对账）。
"""

# MiniMax H3 官方输入规格（references/h3-video-prompt.md §六）
IMG_MAX = 9                 # Images ≤ 9
VIDEO_MAX = 3               # Videos ≤ 3 clips，每段 2-15s、总 ≤15s
AUDIO_MAX = 3               # Audio ≤ 3 clips，每段 2-15s、总 ≤15s
TOTAL_MAX = 12              # Mixed inputs：所有类型文件总数 ≤ 12

# H3 档官方段长区间（判定仍走 video_model.segment_rule(项目模型)；
# 这些常量只留给契约测试与既有别名对账）
SEG_MIN_DUR = 4.0
SEG_MAX_DUR = 15.0

# 单镜时长区间（剧本侧与投喂侧同一条契约）
SEG_SEC_MIN = 1.5
SEG_SEC_MAX = 6.0
# 剧本侧旧名（check_script.shot_contract 对账用），与上面同值
SHOT_SEC_MIN = SEG_SEC_MIN
SHOT_SEC_MAX = SEG_SEC_MAX

# 段内镜数预算：(段秒下限, 段秒上限, 镜数下限, 镜数上限)
SEG_SHOT_BUDGET = ((7, 10, 2, 3), (11, 15, 3, 5))

# 叙事复杂度提醒（纯文字定义的主体不占图槽）
SUBJECT_SOFT_CAP = 9
PROMPT_CHAR_CAP = 7000      # 官方 Prompt length limit ≤ 7000 characters

# 台词/语速口径（剧本机检与提示词编译共用）
CHARS_PER_SECOND_MAX = 5.6  # 字/秒：单镜台词念得完的上限
DIALOGUE_TOLERANCE_SEC = 0.5
SPEECH_MAX_RATIO = 0.75     # 台词密提示线：只提示不判死
LINE_CHAR_MAX = 30          # 单句台字上限
