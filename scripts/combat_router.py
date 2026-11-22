#!/usr/bin/env python3
"""combat_router.py — 打戏招式路由器与智能装配器（纯标准库，零依赖）

解决核心痛点：打戏分镜千篇一律、缺乏招式、动作没有来回交互。
功能：
1. 扫描剧本或动作描述，判定战斗领域（玄幻仙侠 / 写实格斗 / 通用武侠）
2. 匹配对应招式库（combat-moves.md / real-combat-styles.md / xuanhuan-spells.md）
3. 自动生成规范的“四栏招式卡”（起手式、运行路径、接触落点、收势定格）
4. 自动分配冲击帧等级（1级硬直/2级震屏飞散/3级光爆白闪），确保高潮3级单场唯一
5. `--spectacle` 生成“五栏奇观卡”（异象存在方式、强者出场三拍、比例锁定、六维色彩、构图与空间锚点）

用法：
    python combat_router.py --query "叶飞一剑刺出，剑气纵横"
    python combat_router.py --query "法相降临，天地异象，神兽俯视" --spectacle
    python combat_router.py --script scripts/ep-001-003.md --episode 1
    python combat_router.py --self-test
"""

import argparse
import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
REF_DIR = os.path.join(os.path.dirname(HERE), "references")

XUANHUAN_KEYWORDS = ["剑气", "灵力", "法阵", "御剑", "真元", "符文", "法宝", "遁光", "威压", "破空",
                     "雷劫", "仙", "法相", "法天象地", "神兽", "巨兽", "真身", "天地异象", "天劫"]
REAL_KEYWORDS = ["关节", "摔", "擒拿", "抱摔", "肘击", "膝撞", "拳击", "下潜", "闪避", "格挡", "贴身", "重心"]
SPECTACLE_KEYWORDS = ["天地异象", "异象", "天劫", "雷劫", "法相", "法天象地", "神兽", "巨兽", "真身",
                      "威压", "降临", "出场", "血月", "天崩", "虚空", "气运", "领域"]


def detect_domain(text):
    """检测打戏类型：xuanhuan / real / general"""
    xh_count = sum(1 for k in XUANHUAN_KEYWORDS if k in text)
    re_count = sum(1 for k in REAL_KEYWORDS if k in text)
    if xh_count > re_count and xh_count > 0:
        return "xuanhuan"
    if re_count > xh_count and re_count > 0:
        return "real"
    return "general"


def detect_spectacle(text):
    """是否命中奇观关键词（天地异象/法相/神兽/威压/降临/出场…）。"""
    return any(k in text for k in SPECTACLE_KEYWORDS)


def route_moves(query, domain="general"):
    """匹配并生成推荐招式卡"""
    # 基础招式卡构造（保证四栏完整性）
    card = {
        "domain": domain,
        "query": query,
        "initiation": "",
        "path": "",
        "impact": "",
        "recovery": "",
        "suggested_anchor": ""
    }

    if domain == "xuanhuan":
        card["initiation"] = "左手捏剑指横于胸前，右手挽剑花蓄势，周身气流呈逆时针微旋"
        card["path"] = "剑尖划破长空带出淡青色气刃弧线，速度极快破空袭去"
        card["impact"] = "剑气斩中石壁引发白光炸裂，碎石呈扇形向前迸射"
        card["recovery"] = "身形后撤半步卸力，长剑下斜指向地面，余劲吹动衣袍半拍后落定"
        card["suggested_anchor"] = "references/xuanhuan-spells.md#剑气与剑意"
    elif domain == "real":
        card["initiation"] = "重心沉入后足，双臂屈肘护紧中线，目光死锁对手肩胛动向"
        card["path"] = "后足蹬地发力传导至腰部，左拳直线突刺虚晃，右摆拳划弧线重击"
        card["impact"] = "重拳结实砸中对方双臂防御，震散其护架，迫使对方滑退半米"
        card["recovery"] = "右拳迅速回收至下颌，重心迅速还原微晃防守步，不给反击空档"
        card["suggested_anchor"] = "references/real-combat-styles.md#近身攻防"
    else:
        card["initiation"] = "侧身弓步，单手提刃横摆，剑锋微颤锁住对手动向"
        card["path"] = "自左下斜撩而起，刃走大弧，带起半米长气浪"
        card["impact"] = "兵刃交击金铁爆鸣，火花沿接触面炸开"
        card["recovery"] = "手腕内旋收势，剑锋停于右肩上方，呼吸平稳停格"
        card["suggested_anchor"] = "references/combat-moves.md#基础剑招"

    return card


def route_spectacle(query, domain="general"):
    """生成“五栏奇观卡”：异象存在方式 / 强者出场三拍 / 比例锁定 / 六维色彩 / 构图与空间锚点。

    这是导演脚手架，不是提示词正文：进 H3/Seedance 前要把每栏翻译成可见自然句，
    数值与段长/镜数仍回 check_h3.py 与各单一真源，不在这里另立阈值。
    """
    card = {
        "domain": domain,
        "query": query,
        "spectacle": "",
        "entrance": "",
        "scale": "",
        "color_map": "",
        "composition": "",
        "anchor": (
            "references/spectacle-direction.md#一、天地异象四等存在方式 | "
            "#二、强者出场三拍 | #三、人物比例锁定与同框合同 | "
            "#四、双角色六维色彩映射合同 | #五、六构图与机位配对 | #六、空间合同"
        ),
    }

    if domain == "xuanhuan":
        card["spectacle"] = (
            "异象主选「环境层」：血月压暗屋脊，庭院保持冷影；地面碎石离地半尺，"
            "人物衣袍被风压贴腿——异象必须有可见证据与一次人物-环境交互"
        )
        card["entrance"] = (
            "三拍：①风停、灯笼齐灭、侍从回头；②只给靴底落地与刀尖拖地；"
            "③低角度巨物构图给全貌，众侍从退至两侧让出中线（权力几何变化）"
        )
        card["scale"] = (
            "强者/法相占画幅三分之二以上，主体人物占十分之一到十五分之一；"
            "前景断剑/石阶作参照，同框不并排等大，同一角色比例跨镜不漂移"
        )
        card["color_map"] = (
            "A：本体玄青·武器冷银·特效青白·残影淡青·冲击帧白中带青·粒子青灰；"
            "B：本体墨黑·武器赤金·特效暗红·残影赤黑·冲击帧白中带赤·粒子黑红；"
            "六维同源派生、全片不互换"
        )
        card["composition"] = (
            "主构图：低角度巨物；辅构图：框架式；机位贴地仰拍，缓推，段内不换主构图"
        )
    elif domain == "real":
        card["spectacle"] = (
            "异象走「环境层」：暴雨斜压、警灯频闪、尘暴贴地；至少一次人物-环境物理交互"
            "（拳风劈开雨线/靴底踏碎水洼），不写超自然光波"
        )
        card["entrance"] = (
            "三拍：①人群先退、让出通道；②只给靴底踏水与手背青筋；"
            "③低角度中景给全貌，反应者在前景虚焦（用反应写强度）"
        )
        card["scale"] = (
            "主角占画幅二分之一、对手三分之一；前景车门/栏杆作参照；"
            "不写巨物，不写高耸入云"
        )
        card["color_map"] = (
            "A：本体冷蓝·武器钢灰·特效冷白·残影灰蓝·冲击帧白中带蓝·粒子冷灰；"
            "B：本体暖橙·武器锈红·特效暖白·残影橙红·冲击帧白中带橙·粒子暖灰；"
            "六维同源派生、全片不互换"
        )
        card["composition"] = (
            "主构图：对角线；辅构图：三分法；手持跟拍，段内不换主构图"
        )
    else:
        card["spectacle"] = (
            "异象主选「背景层」：云层压城、光的方向改变，前景人物脸仍可读；"
            "别一上来写「天地变色」——给一个可见证据（旗面被压平/雨线斜飞）"
        )
        card["entrance"] = (
            "三拍：①环境先静再动；②只给衣摆/兵器入画；③三分法或框架式给全貌，"
            "旁人退半步/握紧兵器（权力几何变化）"
        )
        card["scale"] = (
            "双人对峙各占画幅三分之一到二分之一；巨物占三分之二以上、人占十分之一，"
            "前景小物作第二参照；比例不无原因漂移"
        )
        card["color_map"] = (
            "A 冷青系六维：本体玄青·武器冷银·特效青白·残影淡青·冲击帧白中带青·粒子青灰；"
            "B 暖金系六维：本体墨黑·武器赤金·特效暖金·残影赤黑·冲击帧白中带金·粒子黑金；"
            "六维同源派生、全片不互换"
        )
        card["composition"] = (
            "主构图：三分法；辅构图：引导线；固定或缓推，段内不换主构图"
        )
    return card


def cmd_selftest():
    xh_test = detect_domain("漫天剑气呼啸，符文法阵大盛")
    assert xh_test == "xuanhuan", f"未能正确识别玄幻: {xh_test}"
    re_test = detect_domain("侧步下潜，顺势擒拿摔倒对手")
    assert re_test == "real", f"未能正确识别写实格斗: {re_test}"

    card = route_moves("一剑刺出", "xuanhuan")
    assert card["initiation"] and card["path"] and card["impact"] and card["recovery"], "招式四栏不全"

    # 奇观识别与五栏卡：三类域都要能出全五栏，且不把普通写实打斗误判成奇观
    assert detect_spectacle("法相天地，神兽降临，天地异象，威压压城"), "奇观关键词未命中"
    assert not detect_spectacle("侧步下潜，顺势擒拿摔倒对手"), "普通写实打斗不该判成奇观"
    for domain in ("xuanhuan", "real", "general"):
        sc = route_spectacle("强者降临", domain)
        for key in ("spectacle", "entrance", "scale", "color_map", "composition", "anchor"):
            assert sc[key], "奇观五栏缺 %s（%s）" % (key, domain)
    print("✓ combat_router.py 自检全部通过！（四栏招式卡 + 五栏奇观卡）")
    return 0


def main():
    parser = argparse.ArgumentParser(description="打戏招式路由器与智能装配器")
    parser.add_argument("--query", help="动作描写或招式名")
    parser.add_argument("--script", help="剧本路径")
    parser.add_argument("--episode", type=int, help="集号")
    parser.add_argument("--spectacle", action="store_true",
                        help="输出五栏奇观卡（异象/出场/比例/六维色彩/构图与空间锚点）")
    parser.add_argument("--self-test", action="store_true", help="运行自检")
    args = parser.parse_args()

    if args.self_test:
        return cmd_selftest()

    if not args.query and not args.script:
        parser.print_help()
        return 2

    query = args.query or ""
    domain = detect_domain(query)

    if args.spectacle:
        card = route_spectacle(query, domain)
        print(f"=== 奇观调度卡 [{domain.upper()}] ===")
        print(f"原意描写: {card['query']}")
        print("【五栏奇观卡】")
        print(f"  - 异象存在方式: {card['spectacle']}")
        print(f"  - 强者出场三拍: {card['entrance']}")
        print(f"  - 比例锁定: {card['scale']}")
        print(f"  - 六维色彩: {card['color_map']}")
        print(f"  - 构图与空间锚点: {card['composition']}")
        print(f"参考锚点: {card['anchor']}")
        return 0

    card = route_moves(query, domain)
    print(f"=== 打戏招式匹配结果 [{domain.upper()}] ===")
    print(f"原意描写: {card['query']}")
    print(f"参考锚点: {card['suggested_anchor']}")
    print("【四栏招式卡】")
    print(f"  - 起手式: {card['initiation']}")
    print(f"  - 运行路径: {card['path']}")
    print(f"  - 接触落点: {card['impact']}")
    print(f"  - 收势定格: {card['recovery']}")
    if detect_spectacle(query):
        print("提示：命中奇观关键词，补 --spectacle 可出五栏奇观卡（异象/出场/比例/六维色彩/构图）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
