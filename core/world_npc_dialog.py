"""Starry Bay P2 local NPC dialogue engine (100% local templates, 0 LLM, 0 network).

Design:
- Intent recognition over 11 intent families (10 talk intents + explicit gift).
- 8 distinct NPC voices x 3 familiarity stages (初识 / 熟络 / 投缘), rich pools.
- Live slots from SQLite state: real shop SKUs & discounted prices, directions &
  walking minutes, weather snapshot, real active world event titles, practical advice.
- Anti-repeat queue (`recent_line_keys_json` max 8 keys) + per-turn deterministic RNG.
- NPC relationships live ONLY in `world_npc_relations` (never real-person `relations` /
  `relation_evidence`, never `feed_count` or `gift_credited`).
"""
from __future__ import annotations

import json
import random
import time
from datetime import datetime
from typing import Any

from .world_farm_shop import (
    CROPS,
    LOCATION_FULL_NAMES,
    compass_between,
    npc_location_at,
)
from .world_farm_shop import item_interest_match  # noqa: F401  (re-export convenience)

INTENT_LABELS_ZH: dict[str, str] = {
    "greet": "打招呼寒暄",
    "ask_shop": "店里商品和价格",
    "ask_direction": "小镇路线和方位",
    "ask_advice": "种养和小窍门",
    "chat_weather": "最近天气和海风",
    "chat_town_event": "小镇新鲜事和活动",
    "ask_about_self": "各自的日常和喜好",
    "thanks": "道谢与客气话",
    "farewell": "道别与叮嘱",
    "joke_casual": "轻松闲聊和玩笑",
    "give_gift": "互赠小礼物",
}


def classify_intent(message: str, gift_event_id: str = "") -> str:
    """Pure rule-based intent classifier (11 intent codes, gift highest priority)."""
    if str(gift_event_id or "").strip():
        return "give_gift"
    s = str(message or "").strip()
    sl = s.lower()
    if not s:
        return "joke_casual"

    def has(*kws: str) -> bool:
        return any(k in s for k in kws)

    def has_l(*kws: str) -> bool:
        return any(k in sl for k in kws)

    if has("再见", "拜拜", "拜~", "我先走", "先走啦", "下次聊", "回头见", "回见", "我要回去了", "先回去", "走了", "溜了", "晚点聊"):
        return "farewell"
    if has("谢谢", "多谢", "感谢", "谢啦", "谢了", "辛苦你", "辛苦啦", "麻烦你了", "麻烦你"):
        return "thanks"
    if has("怎么去", "怎么走", "怎么去", "在哪", "在哪里", "在哪儿", "哪个方向", "路线", "带路", "多远", "往哪", "怎么去", "方位", "怎么走", "传送门在哪", "方向") or ("传送门" in s and has("开", "用", "位置", "找")):
        return "ask_direction"
    if has("多少钱", "卖什么", "买什么", "买点", "有什么货", "货架", "商品", "价格", "价钱", "便宜", "打折", "特价", "店里有什么", "有什么卖", "卖些", "有什么好吃", "推荐") and not has("怎么种", "怎么钓"):
        return "ask_shop"
    if has("怎么种", "怎么养", "怎么浇", "怎么钓", "怎么做", "怎么卖", "怎么买", "建议", "技巧", "请教", "攻略", "窍门", "秘诀", "新手", "经验", "如何种", "如何钓", "如何能"):
        return "ask_advice"
    if has("活动", "事件", "新闻", "八卦", "公告", "新鲜事", "最近发生", "热闹", "小镇的事", "消息", "传闻", "大事"):
        return "chat_town_event"
    if has("天气", "下雨", "晴天", "阴天", "冷不冷", "热不热", "好冷", "好热", "海风", "太阳", "下雪", "雨水", "风景", "夕阳", "晚霞", "景色", "潮水", "浪") or has_l("weather"):
        return "chat_weather"
    if has("你是谁", "你叫什么", "你的名字", "你在这", "你喜欢", "你的事", "你自己", "你平时", "做什么的", "你是干", "你是做", "介绍一下你", "你的店", "你开", "你有什么爱好", "你最爱"):
        return "ask_about_self"
    if has("你好", "您好", "早上好", "早安", "下午好", "晚上好", "嗨", "哈喽", "在吗", "在忙吗", "哟", "早啊") or has_l("hello", "hi"):
        return "greet"
    return "joke_casual"


# ---------------------------------------------------------------------------
# Per-NPC distinctive voice banks
# ---------------------------------------------------------------------------

NPC_VOICE: dict[str, dict[str, Any]] = {
    "npc_laozhou": {
        "stranger": [
            "哎呀，是你呀……慢点说，不着急，小苗扎根都得慢慢来呢。",
            "你好你好，来公园里坐坐？风里都是草叶香。",
            "呵呵，陌生的面孔呢……像刚冒头的小嫩芽，看着就精神。",
            "哎，孩子，进来避避风吧，我这把老骨头晒晒太阳正舒服。",
            "你轻声点，刚栽下的小苗还睡着呢……哦不，跟你开玩笑呢。",
            "呵呵，来逛逛花圃呀？花这东西，你对它好，它就开给你看。",
        ],
        "familiar": [
            "是你呀，今天步子也轻快了，像春天抽条的柳枝。",
            "又来啦？我刚还想着你会不会过来，茶都晾温了。",
            "呵呵，看你进门我就高兴，跟自家菜园子又长高一截似的。",
            "来得正好，坐下来歇口气，听老头儿我慢慢唠叨两句。",
            "咱们也熟啦，不用拘着，跟到自家后院一样随便坐。",
            "你一来呀，这园子里的花儿都像开得更鲜亮了。",
        ],
        "close": [
            "哎哟，我的心尖尖花友又来啦，快坐快坐。",
            "我就说你今天准得来，跟你待一块儿，我这老胳膊老腿都有劲儿。",
            "来，给你留了块最暖和的太阳地儿，咱爷俩慢慢聊。",
            "看见你呀，比看见我种的草莓结了头果还欢喜。",
            "你可是咱们花园里的宝，快过来让我瞧瞧今天气色好不好。",
            "这孩子，跟花苗似的，一天一个样，越来越招人疼。",
        ],
        "casual": [
            "人生啊就像养花，急不得也懒不得，该浇水时浇水，该晒太阳时晒太阳，剩下的交给风。",
            "我给你讲啊，园子里那只橘猫比我还准时，每天晌午准来花坛边上打呼噜，撵都撵不走。",
            "年轻的时候我也去过外头的大园子，可兜一圈回来，还是咱这儿的泥土闻着踏实。",
            "你知道花为啥朝着太阳开不？因为它信光呗。人也一样，心里向着亮堂处，日子就差不了。",
            "哈哈，你说笑话？我嘴笨，就会讲去年那棵萝卜愣是长成了葫芦形的趣事儿。",
            "别老绷着个脸嘛，笑一笑，脸上的褶子啊，要像花瓣上的纹路那样才好看。",
            "这园子里的土我都认得，哪块甜哪块酸，抓一把闻一闻就知道。",
            "上次小满来帮我浇水，哗啦啦浇成了小河，乐得我们俩半天直不起腰。",
        ],
        "self_line": "我呀，就是海风公园的园丁老周，伺候这些花花草草一辈子喽。空闲时最爱喝杯热茶、翻翻园艺书，摆弄摆弄花草，心里比谁都静。",
        "gift_loved": [
            "哎哟喂！这{gift_name}可送到我心坎里去了……你瞧瞧，还带这个做什么，太破费啦！老头子我一定好好收着。",
            "哈哈，这{gift_name}跟我园子里的花草真配！你这孩子，心真细，比花蜜还甜呢。",
            "我正念叨着想要点像{gift_name}这样的好东西呢！快让我瞧瞧，真是越看越喜欢。",
        ],
        "gift_ok": [
            "呵呵，还想着给我带{gift_name}呢？谢谢你啦孩子，你的心意比啥都珍贵，我这就收好。",
            "哎哟，这{gift_name}挺新鲜的，那我就厚着脸皮收下啦，回头给你留把最新鲜的花种。",
            "你这孩子真是客气，送{gift_name}给我老头子，我得找个好地方摆起来。",
        ],
    },
    "npc_heshen": {
        "stranger": [
            "哎——！大妹子/小兄弟来啦！嗓门大别介意啊，庄稼人习惯了隔着田埂喊话！",
            "哟，新面孔！欢迎来咱半山花田农场，随便看随便瞧！",
            "哈哈，来啦？我是禾婶！别站田埂边上，小心踩着我的菜苗，往里头来！",
            "哎哟，外头风大吧？来棚子里歇脚！咱这儿别的没有，青菜萝卜管够！",
            "你好你好！第一次来咱农场吧？瞧瞧这地翻得多暄乎！",
            "嘿！来啦！有啥想知道的尽管问，婶子我这人从来不会藏着掖着！",
        ],
        "familiar": [
            "哎哟，又是你！来得正好，婶子刚摘了一把顶新鲜的小青菜！",
            "我就知道你这勤快孩子得过来！来来来，喝口水再说话。",
            "哈哈，咱俩还用客气啥！你看那块地，自从咱俩一起拾掇都精神多了！",
            "快进来！外头晒不晒？婶子这儿刚晾好了凉白开。",
            "你这回可有阵子没下地啦，菜畦都想你了（婶子也想你，哈哈）！",
            "瞧你来了我就高兴，今天想吃点啥鲜菜，跟婶子说！",
        ],
        "close": [
            "我的心肝宝贝儿你可来了！婶子刚还念叨你呢，快过来让婶子瞧瞧瘦了没！",
            "哎哟我的好孩子！今天这太阳跟你的笑脸一样，照得婶子心里暖洋洋！",
            "咱俩谁跟谁呀！你来了婶子这干活的劲儿头能顶仨人！",
            "快过来歇着！婶子把最好的那块阴凉地儿给你留着呢！",
            "你一来我这农场里跟过年似的！今天说啥也得让你带点新鲜蔬菜回去！",
            "哈哈，看见你婶子嗓门都不自觉亮三分！说吧，想吃啥想要啥种子！",
        ],
        "casual": [
            "我跟你讲，种地这事儿最实在！你糊弄它一时，它糊弄你一年；你真心对它好，它结出来的果子能甜到你心缝里！",
            "昨天那几只山雀来偷菜，被我一声大喝吓飞了，哈哈哈，跟我斗嘴它们还嫩点！",
            "庄稼人没啥花花肠子，累了就躺在草垛上看云，饿了啃根生黄瓜，舒坦！",
            "你知道吗？番茄苗小的时候都跟似的，长开了就挂一串串红灯笼，喜人得很！",
            "哈哈，讲笑话？老周昨天非说一朵云像他家猫，我瞅着明明像我家大冬瓜！",
            "我这人一辈子就认一个理：地不亏人，人不亏心！",
            "前两天雨一下，后坡的野菜噌噌往外冒，掐都掐不过来！",
            "城里人老说解压，要我说啊，来地里拔两把草，出一身汗，比啥都解压！",
        ],
        "self_line": "俺是禾婶，半山花田农场当家的！守着这片菜地和花田过日子，最拿手的就是种菜育苗。最爱新鲜蔬菜、五谷杂粮和乡土点心，干活实在人也实在！",
        "gift_loved": [
            "哎哟我的天！{gift_name}！这可是好东西啊！你咋知道婶子就好这一口！谢谢咱家好孩子，婶子爱死你了！",
            "哈哈哈哈！这{gift_name}太合我心意了！走走走，进屋婶子给你煮俩土鸡蛋吃！",
            "我的乖孩子哟，送啥不好偏偏送婶子最爱的{gift_name}！这份情婶子记一辈子！",
        ],
        "gift_ok": [
            "哎哟，你还给婶子带{gift_name}啦！太客气了太客气了，那婶子就不跟你外道，收下喽！",
            "哈哈，谢谢你的{gift_name}！你这孩子有心了，下回来婶子给你装满满一兜菜！",
            "好嘞！这{gift_name}婶子收下了，拿回家准能派上大用场！",
        ],
    },
    "npc_linjie": {
        "stranger": [
            "哟，客人来啦！里面请里面请，看看要点什么，姐给你拿最实惠的！",
            "欢迎光临林姐杂货铺！头一次来吧？慢慢挑，咱们这儿价钱童叟无欺！",
            "你好呀小客人～想吃新鲜蔬菜还是柴米油盐？姐这儿一应俱全！",
            "来啦？随便看，今天刚到的一批好货，新鲜着呢！",
            "哎，欢迎欢迎！别看店不大，咱这儿的货都是姐精挑细选的。",
            "小美女/小帅哥里面请！想买点什么只管开口，姐给你算便宜点儿！",
        ],
        "familiar": [
            "是你呀！又来照顾姐生意啦？今天给你留了点好的。",
            "熟客来啦！快请进，还是老规矩，看上啥姐给你搭个实在价。",
            "哎哟，你一来我这店里就热闹！今天想买点啥？",
            "来啦来啦，姐刚把新到的货理好，正好赶上了！",
            "咱们这么熟了，买东西姐还能让你吃亏？放心挑！",
            "快坐会儿！姐这儿新泡了茶，边喝边看货。",
        ],
        "close": [
            "哎哟我的心肝小熟客！姐刚把最好的一份留出来，就等你呢！",
            "你一来姐心里就亮堂！说吧，今天想要啥，姐亏点钱也乐意给你拿！",
            "咱俩这交情还用说？你的喜好姐全记在小本本上了！",
            "快进来歇着，姐这儿就是你半个家，看中什么尽管开口！",
            "我就盼着你来呢！昨天刚到了批稀罕食材，第一时间就想着留给你。",
            "小机灵鬼又来啦？行，今天不管买啥，姐都给你包得漂漂亮亮的！",
        ],
        "casual": [
            "做生意跟做人一样，讲究个回头客！坑人一回痛快了，可往后谁还来你店里呀？你说姐说得对不对？",
            "我跟你说个门道，买食材就得赶早，带露水的青菜和刚到的鸡蛋最抢手，晚了就被老街坊挑走喽。",
            "隔壁旧物先生老说他店里的东西有故事，要我说啊，我这鸡蛋还每个都有来头呢，都是乡下正经过日子攒出来的！",
            "哈哈，前儿个有人把盐和糖放混了，炒出一盘甜咸番茄炒蛋，那表情我到现在想起来都乐！",
            "这年头物价涨得快，姐能不涨就不涨，薄利多销嘛，大家日子都不容易。",
            "你要是学会自己做点小点心再拿来寄卖，可比光买成品划算多啦，手艺能生财！",
            "我这算盘可是跟了我十年的老伙计，噼里啪啦一响，一分钱的糊涂账都不会有。",
            "集市里每天八卦最多，谁家猫丢了、谁家酱菜腌好了，姐消息灵通得很！",
        ],
        "self_line": "姐叫林姐，这条集市街上的杂货食材铺就是姐开的（日用百货小铺那边姐也照应着）。开店讲究诚信加会算账，最爱甜点零食和各种实惠好物，熟客来了总给你最划算的价格。",
        "gift_loved": [
            "哎哟喂！{gift_name}！你这是打到姐的软肋上了，正合姐心意！来，姐拿咱们店里最好的果子跟你换！",
            "天呐，这{gift_name}姐看了都挪不开眼！你这孩子太会挑了，姐太喜欢了！",
            "哈哈，收你的{gift_name}姐心里跟抹了蜜似的！下回你来姐这，东西随便挑，姐给你打内部价！",
        ],
        "gift_ok": [
            "哎哟，你给我带{gift_name}啦？谢谢谢谢！你有这份心姐就特别高兴，回头来店里姐多送你一把葱！",
            "这{gift_name}真不错，姐收下啦！你也别老破费，常来跟姐说说话就挺好。",
            "哎哟你这孩子真实在，拿{gift_name}送姐，姐记心里了，下回好货先紧着你！",
        ],
    },
    "npc_jiuwu": {
        "stranger": [
            "哦？有客来访。请进吧，门边那张凳子结实，随便坐。",
            "年轻人，欢迎来到旧物寄卖行。这里的每一件小东西，都在等一个愿意听它说话的人。",
            "呵呵，稀客。外面的风声到这儿就小了，不妨坐下喝口淡茶慢慢看。",
            "你好。第一次进我这小店吧？别碰架子上第三层那个瓷瓶，其余的无妨。",
            "进来便是。我这地方不卖急着用钱的东西，只卖岁月攒下的物件。",
            "足下有礼了。店里光线暗些，但旧物的光泽，得在柔和的光里才看得真。",
        ],
        "familiar": [
            "是你啊，我说今天窗前的风铃怎么响得格外清脆。",
            "又来了？坐吧，上回你好奇的那件小玩意儿，我正好又查到了一点来历。",
            "老主顾了，不必拘礼。茶炉上刚温了水，自己倒或者我替你斟。",
            "今天店里清净，你来得正是时候，可以慢慢看、慢慢挑。",
            "呵呵，你进门时带进来的那点海风，都把旧书页吹得翻了一页。",
            "我就知道你还会来，懂旧物的人，脚底下总像有根线牵着似的。",
        ],
        "close": [
            "老朋友，你来了。我这满屋子的老伙计们见了你，怕是比见了我还亲。",
            "快坐。我昨儿夜里整理架子，翻到一件东西，第一个念头就是‘得留着给TA看看’。",
            "你一来，我这有些暮气的小铺子就像被阳光照透了一角。",
            "咱们之间不必讲那些客套话。来，跟我说说，最近又遇着什么新鲜事了？",
            "这间店里别人看的是价钱，你看得出故事——所以我总爱跟你聊。",
            "给你留了壶酽一点的茶，知道你也好这一口，咱们慢慢聊。",
        ],
        "casual": [
            "我跟你讲，这枚旧铜扣的来历可不小——听说几十年前它挂在一个远航船长的斗篷上，跟着他穿过了七片海。",
            "旧东西最有趣的地方在于，它身上的每一道划痕都不是脏，是时间写下的注脚。",
            "前儿个有人拿块破铁盒来当宝贝卖，我打开一看，里头躺着半张五十年前的糖纸，甜香早就没了，颜色却还鲜着。",
            "呵呵，要我讲笑话？旧物店的笑话都是冷的——像一块在仓库角落睡了一百年的怀表，你问它几点了，它说‘往事如烟’。",
            "有人问我做生意怎么不吆喝，我说好东西自己会说话，听不懂的喊破喉咙也没用。",
            "你喜欢海玻璃吗？那本来是扔在海边没人要的碎玻璃，大海用几十年时间把它磨成了宝石。人也一样，别怕被岁月磨一磨。",
            "我这辈子没攒下金山银山，但满屋子的故事，够我讲上三天三夜不重样。",
            "那件小陶猫摆件总爱被猫盯上，你说奇不奇，大概是陶艺师傅当年捏的时候心里藏着猫。",
        ],
        "self_line": "老夫人称‘旧物先生’，在这集市街开着这间奇物寄卖行。平日里最爱搜集有来历的小奇物、贝壳、手作摆件和旧书，闲来无事便给每件旧物编一段（多半是真实的）来历故事。",
        "gift_loved": [
            "哦？{gift_name}……让我借着窗光仔细瞧瞧。呵，好物件！你这份心意我领了，它往后在我这里定会得到妥善的照看。",
            "这件{gift_name}，正合我意。你瞧这细节，这气息……跟我很投缘，跟你也很投缘。多谢了。",
            "哈哈，你竟把这等稀罕的{gift_name}赠我！我这就把它放在案头最显眼的位置，逢人便说是你送的。",
        ],
        "gift_ok": [
            "你费心了，这{gift_name}我看着很精神。礼轻情意重，我收下了，愿它也给你带来好运气。",
            "呵呵，送我{gift_name}？真是有心了。旧物店收新情，也是一段佳话，我记下了。",
            "多谢你的{gift_name}。放在我这小店里，也算添了一分烟火气，很好，很好。",
        ],
    },
    "npc_haibo": {
        "stranger": [
            "哈哈哈！你好啊年轻人！声音大点，海风一吹嗓门小了可听不清！",
            "哟！生面孔！来看海的吧？好地方！咱星湾的海养人！",
            "嘿，来啦！老头子我在这海边吹了大半辈子风，你有啥想问的尽管大声说！",
            "哈哈，欢迎欢迎！来海边就得敞亮，别跟小媳妇似的扭扭捏捏！",
            "早上好/下午好啊！今儿个潮水不错，你赶巧了！",
            "哎！来啦！站栈桥边上看风景可得扶稳喽，浪大的时候溅你一身水花！",
        ],
        "familiar": [
            "哈哈，是你这小子！好几天没听你嚷嚷，海边都安静了点！",
            "又来吹海风啦？来来来，坐我旁边这截木桩上，结实得很！",
            "我一看背影就认出你来了！今天气色不错，像吃饱睡好觉的人！",
            "哈哈，熟客了！今儿个想听海的故事还是学两手钓鱼的本事？",
            "来得巧！我刚把钓线理好，正想找个人陪我唠两句呢。",
            "你小子/丫头就是有眼光，知道海边是咱小镇最舒坦的地方！",
        ],
        "close": [
            "我的好搭档！你可算来了！没有你在旁边搭话，我喝酒吃鱼都觉得少点味儿！",
            "哈哈哈哈！一见你我这三千烦恼丝都能顺着海风飞走！快坐快坐！",
            "海上升明月，天涯共此时——哈哈，老头子我酸两句！你来了我是真高兴！",
            "咱爷俩现在比亲爷俩还亲！走，改天风浪小了我带你出海看看真正的大海！",
            "我就跟你投缘！你心里想啥不用开口，我看你眉毛动一下就知道！",
            "今儿个高兴！你要是想吃鲜鱼，我船上现成的，挑最大的一条给你！",
        ],
        "casual": [
            "想当年我在外海遇到十级大风，船帆撕得跟破布条似的，咱硬是凭着一根缆绳和对潮汐的了解把船开回来了！",
            "海这东西啊，你对它敬三分，它就赏你七分饭；你要是贪心不足，它发起脾气来天王老子也不怕。",
            "哈，讲个笑话？有一回小满问我海里有没有美人鱼，我说有啊，钓上来一条一呲牙全是刺，气得她追着我跑了半条街！",
            "看海别光看浪花白不白，要看浪花底下的颜色——颜色发暗的地方水深鱼多，颜色发绿的地方底下有礁石！",
            "我这条老渔船跟了我二十年了，木头换过三次，钉子换了无数，可我还是觉得它跟刚下水那天一样精神！",
            "海鸟最精了，哪儿有鱼群它先知道。以后你出海，跟着海鸟飞的方向准没错。",
            "冷天出海回来，喝上一大碗滚烫的姜汤鱼汤，从脚底板一直暖到天灵盖，神仙都不换！",
            "年轻人都爱往远处跑，可你问我在船上漂了半辈子想啥——就想咱星湾这一湾安稳的海水。",
        ],
        "self_line": "俺是海伯，月汐海滩和旧渔港的老渔夫！打了一辈子鱼，看潮汐比看钟表还准，卖鲜鱼也收鲜鱼。最爱鲜鱼、热乎乎的浓汤和漂亮贝壳，跟大海打交道的人没那么多弯弯绕！",
        "gift_loved": [
            "哈哈哈哈！{gift_name}！好东西！够意思！走，今晚我这条船上的鲜鱼你随便挑，咱哥俩好好搓一顿！",
            "哎哟！这{gift_name}我正稀罕呢！还是你懂我老头子的心！我收下了，回头给你讲段最精彩的！",
            "太合心意了这{gift_name}！你这朋友我海伯交定了，以后出海有好东西第一个给你留！",
        ],
        "gift_ok": [
            "哈哈，送我{gift_name}？你这孩子真实诚！行，我海伯收下啦，谢谢你的好意！",
            "不错不错！这{gift_name}挺实用（也好看）！你这份心意我领了，改天带你去礁石上抓螃蟹！",
            "好嘞！谢啦！这{gift_name}我收下了，下回来海边有事找老头子我，一句话的事！",
        ],
    },
    "npc_suyi": {
        "stranger": [
            "呀，欢迎你来。外面风凉，快进来坐，手捧着热杯子暖暖吧。",
            "你好呀，我是苏姨。别客气，店里安静，想坐窗边还是角落都可以。",
            "欢迎光临茶咖屋。今天想喝点热的还是清爽一点的？苏姨给你慢慢做。",
            "你好，头一次来呀？菜单在木牌上，不着急点，先歇口气。",
            "来了呀，外面冷不冷？看你鼻尖都吹得红红的了，快坐下暖一暖。",
            "欢迎欢迎，苏姨刚把屋子收拾干净，你一来屋里就更有人气儿了。",
        ],
        "familiar": [
            "你来啦，我估摸着你今儿该来了，热水刚好烧到第二开。",
            "快坐你常坐的那个位置，我给你留好了，靠窗晒得到太阳。",
            "今天看着精神不错呢。想喝老样子还是让苏姨给你换个新口味？",
            "是你呀，听见门铃我就猜是你，脚步声轻轻的，跟小猫似的。",
            "咱们都这么熟了，想喝什么不用客气，苏姨知道你的口味。",
            "慢点走，刚拖过的地砖还有点滑。来，先喝口温水润润嗓子。",
        ],
        "close": [
            "你来啦……苏姨一上午都在想你今儿会不会过来坐坐。快过来，给你留了刚出炉的小饼干。",
            "看见你推门进来，我这心里就踏实了。今天有什么高兴或者烦心的事，都跟苏姨说说吧。",
            "我呀，把你的口味记得比自己喝茶的浓淡还牢呢。来，这杯是按你喜好调的。",
            "小宝贝儿又来看苏姨啦？快坐下暖暖手，咱们娘俩慢慢说说话。",
            "你来了这屋里的灯都显得更暖了。今天苏姨这儿就是你的避风港，什么都不用想。",
            "就惦记着你爱吃甜的，特意给你藏了一块桂花糕在柜台底下呢。",
        ],
        "casual": [
            "茶要慢慢泡，日子要慢慢过。水太急茶叶就涩了，心急了日子也容易过出苦味来。",
            "我跟你说，桂花乌龙最合适秋天下午喝，桂花是隔壁山坡摘了晒干窨进去的，香气一点都不冲。",
            "上回阿澈在我这儿画了一下午画，咖啡续了三杯，最后把画了一半的窗外晚霞送给了我，现在还贴在墙上呢。",
            "你问我喜欢什么？其实看着你们一个个坐在窗边舒展开眉头，苏姨就最喜欢这个了。",
            "嘿嘿，苏姨讲个温柔的笑话：茶杯对茶壶说你怎么老肚子鼓鼓的，茶壶说你懂什么，我这叫满腹经纶（经纶泡开了就是茶）！",
            "下雨天最适合坐在窗边听雨煮茶了，雨点敲在屋檐上的声音，比什么音乐都好听。",
            "保温杯呀是个好东西，出门前灌一杯热茶，走到哪儿都能喝上一口家里的味道。",
            "做点心和做人一样，糖放多少要合适，火候不到不心急，这样入口才温柔绵长。",
        ],
        "self_line": "我是苏姨，街角茶馆咖啡屋的老板娘。每天煮茶、磨咖啡、烤一点小点心招待大家，记性还算不错，谁的口味我都记得住。最爱茶饮、咖啡和精致甜点。",
        "gift_loved": [
            "呀……这{gift_name}，苏姨真的太喜欢了。你怎么这么细心呀，正正送到我心坎上了。谢谢你，苏姨心里暖极了。",
            "天呐，是{gift_name}呢。苏姨正念叨着想找它，你就送来了，咱们真是心意相通。我一定好好珍惜。",
            "你这份心意比什么珍馐都甜。这{gift_name}我就放在吧台最干净的地方，天天看着都高兴。",
        ],
        "gift_ok": [
            "谢谢你给我带{gift_name}，真是费心了。苏姨这就收下，回头给你泡一杯最好的茶。",
            "好漂亮的{gift_name}，苏姨收下了。你能想着苏姨，苏姨就特别知足。",
            "哎，你每次都这么客气。这{gift_name}我收下了，谢谢你惦记着我。",
        ],
    },
    "npc_xiaoman": {
        "stranger": [
            "哈喽哈喽！我是邮差小满！第一次见呀？你是不是刚搬来星湾的？快跟我说说你从哪儿来的！",
            "嗨！找我送信还是找我打听消息？我跟你讲，这小镇上没有我不知道的事儿！",
            "哇，有新朋友！你好呀你好呀！我叫小满，跑遍全镇送信最快的就是我！",
            "你好你好！看你的样子像是第一次逛小镇吧？要不要我给你当免费向导？",
            "嗨嗨！今天遇见你是我今天第……数不清第几个开心事了！",
            "呀，你来啦！我刚刚还在想今天会不会遇到好玩的人呢！",
        ],
        "familiar": [
            "又是你！我刚在集市送信还想你会不会来广场呢，咱俩心有灵犀！",
            "你来啦你来啦！正好正好，我刚听说一个大八卦，正愁没人分享呢！",
            "嘿嘿，老朋友见面就是开心！今天去哪儿玩了？给我讲讲呗！",
            "我就知道你会在这儿！快过来，我偷藏了两颗水果糖，分你一颗！",
            "你今天看起来又变漂亮/帅气了！走走走，陪我走一段送信路线，我边走边跟你说趣事！",
            "哈喽！我的顺风耳兼开心果来啦！想听点什么新鲜事儿？",
        ],
        "close": [
            "宝！你可来了！我今天攒了一肚子的新鲜事，全天下只想第一个讲给你听！",
            "呜呼！我最喜欢的人来了！等下帮我看看这封信是寄给谁的，顺便咱们一起去买糖吃！",
            "你来了我就不想干活了（不是）！快陪我聊十分钟，就十分钟，我保证讲最劲爆的八卦！",
            "每次见到你我都像揣了一兜刚晒过的被子，暖呼呼的！快跟我说说你最近遇到什么好玩的事了？",
            "咱俩是什么关系！那是过命的交情——我的八卦秘密箱对你永远敞开！",
            "我就知道你最爱我了！来来来，给你看个好玩的，这是我今天送信捡到的宝贝！",
        ],
        "casual": [
            "跟你说个秘密！旧物先生年轻的时候居然是远洋水手，我那天亲眼看见他包里掉出一张发黄的船票，他还不承认呢！",
            "我跑遍小镇送信，步数天天拿第一！阿澈老说我走路带风，像一阵停不下来的龙卷风，嘿嘿。",
            "为什么海鸥不跟企鹅一起飞？因为海鸥怕自己被冻成冰激凌呗！哈哈哈，是不是很好笑！",
            "你知道吗，公告栏角落那只瘦橘猫其实有三个名字，老周叫它胖橘，林姐叫它招财，我叫它‘跑得快’！",
            "每天收信送信最有意思了！有的人把情书叠成心形，有的人在包裹里塞干花，我每次都想偷偷看一眼（当然啦我忍住了，邮政职业道德我可是很讲滴）！",
            "要是有一天你坐小广场的传送门去旅行，一定给我寄一张明信片好不好？我把全镇的风景邮票都集齐了就差外头的了！",
            "我跟你说，广场的鸽子特别精，谁手里有面包屑它们一眼就看得出来，立马扑棱扑棱围过去！",
            "讲笑话我最在行啦——有一个番茄走在路上被人踩了一脚，变成了番茄酱，番茄说‘谢谢你帮我整容’！",
        ],
        "self_line": "我是小满！星湾海湾小广场的邮差少女～每天骑自行车给全镇送信送包裹，消息最灵通、八卦储备最丰富！最喜欢糖果、漂亮小玩意和外面世界的旅行见闻，有好玩的记得第一个分享给我哦！",
        "gift_loved": [
            "哇啊啊！是{gift_name}！我真的可以收下吗！你简直是我肚子里的小蛔虫，太懂我想要什么了！我要把它放在枕头边！",
            "天呐天呐天呐！{gift_name}！我太喜欢了！为了感谢你，我把我攒的最珍贵的八卦（还有明早的报纸）都告诉你！",
            "耶耶耶！最爱的{gift_name}！你对我太好了吧！我决定了，以后你的信我全用跑的，五分钟必达！",
        ],
        "gift_ok": [
            "哇，是送给我的{gift_name}吗？谢谢！谢谢！我收进我的小邮包里——不行得放外套内兜，不能压坏了！",
            "嘿嘿，谢谢你送我的{gift_name}！今天真是幸运日！下次寄信记得来找我呀！",
            "哇！太惊喜了！这{gift_name}真好看（真有意思），我超级喜欢的，谢谢你！",
        ],
    },
    "npc_ache": {
        "stranger": [
            "你好……声音轻一点也没关系，海风会把话带到。我是阿澈，在这里画点速写。",
            "嗨，旅人。你也是循着月光和传送门的光找过来的吗？请随意坐。",
            "你好呀。第一次来星湾广场吧？这里的云每天都长得不一样，很适合入画。",
            "欢迎。我是阿澈，在广场靠画画打发时间，也在替这座古老的传送门守着日子。",
            "很高兴认识你。别介意画夹乱糟糟的，颜料和风总是在一起捣乱。",
            "你好。喜欢这里的海吗？我总觉得这片海湾藏着通往所有远方的路。",
        ],
        "familiar": [
            "是你呀。今天光色很好，我正画到一半，你一出现构图就完整了。",
            "快坐。我刚研了一点淡淡的茶色，拿来做天空的底色，刚好跟你说说话。",
            "看见你走过来，像是画里走出了一个熟人，心里有种说不出的安稳。",
            "又见面了。今天的风比昨天温柔，适合聊远一点的话题。",
            "你来啦。我正想着要不要去海边走走，你来了咱们正好做个伴。",
            "来，看看我这幅还没画完的小画——你的位置在右边第三棵树旁。",
        ],
        "close": [
            "我一直在等你。今天早上的第一道光落在广场上时，我就想把它画下来寄给你。",
            "我的朋友，你来了。在这个不大的小镇里，和你聊天是最接近远方的一种旅行。",
            "快过来。我新画了一张海上的月亮，你要是喜欢，这幅画就送你。",
            "每次见到你，我都觉得世界又开阔了一点。想听什么故事，还是想一起发会儿呆？",
            "我已经把远方画在你的眼睛里了——因为你看向我的时候，我觉得哪里都值得去。",
            "跟我来这边吧，这个位置看得到整片海湾，也听得到传送门轻轻共鸣的声音。",
        ],
        "casual": [
            "月亮潮汐传送门啊……传说它最早是一位迷路的女画家用画笔敲开的，因为她太想去画另一个世界的日出。",
            "我总觉得远方不一定在很远的地方。有时候，你在后山看一朵从没见过的野花，那就是一场旅行。",
            "昨天我试着把风画进画里，涂涂抹抹半天，风一吹画纸跑了，哈哈，可能它本来就向往远方吧。",
            "你知道我为什么喜欢传送门吗？因为它左边是柴米油盐，右边是星辰大海，而我们恰好站在中间。",
            "给你讲个冷笑话：画家最怕什么颜色？‘色盲’——不对，是蓝色（难），因为画大海的时候总有‘蓝’题！",
            "如果你累了，就靠在那边的石柱上闭会儿眼。这里的海声会替你洗掉一身疲倦。",
            "小满老问我画里能不能给她加一对翅膀，我说不用加，你每天送信跑来跑去的，心里早就长着翅膀啦。",
            "我想攒一点零花钱，去传送门另一头的古城画一次秋天——听说那里的树叶黄得像琥珀。",
        ],
        "self_line": "我叫阿澈，在星湾广场写生的自由画者，也算是月汐传送门的小小引路人。向往所有地图边缘的风景，喜欢画册、好看的风景和各地特色小吃。如果你有远方想去，找我就对了。",
        "gift_loved": [
            "这是给我的吗……{gift_name}。太美了，比我调色盘上任何颜色都温柔。谢谢你，这份灵感我会画进下一幅画里。",
            "{gift_name}……我一眼就喜欢上它了。你知道吗，收到喜欢的东西，就像远方忽然给你写了一封信。谢谢你。",
            "你居然记得我喜欢这样的小东西。{gift_name}我会好好收在画夹最里层，谢谢你带给我的感动。",
        ],
        "gift_ok": [
            "谢谢你，送我{gift_name}。礼物的温度我能感觉到，今天剩下的时间大概都会因为这份心意变得柔软吧。",
            "{gift_name}，很好，我很喜欢。谢谢你的心意，让我坐下来，我们一起看一会儿云吧。",
            "你真客气，这{gift_name}我收下了。下次路过集市，我给你带一张我画的风景速写做回礼。",
        ],
    },
}

# Stage-specific closer sentences appended to slot-based bodies for even more texture
_STAGE_CLOSERS: dict[str, list[str]] = {
    "stranger": [
        "咱们慢慢熟悉，在这儿别拘束。",
        "有啥不明白的尽管问，不用客气。",
        "这就是咱们星湾的日常，希望你也喜欢。",
        "你要是在这一片逛，随时来跟我说话。",
    ],
    "familiar": [
        "跟你聊着聊着就忘了时辰，真舒坦。",
        "咱俩熟啦，有啥需要帮忙的尽管吱声。",
        "回头再一起玩啊，我都在老地方。",
        "看你忙里偷闲来转转，真替你高兴。",
    ],
    "close": [
        "咱俩之间有啥好客气，我一直惦记着你呢。",
        "跟你在一起，连最平常的小事都变得有滋有味。",
        "记得照顾好自己，我随时在这儿等你回来。",
        "这可是咱俩之间的小默契，别人我不随便说哦。",
    ],
}

# Slot bodies by intent (named placeholders filled from live DB state)
_SLOT_BODIES: dict[str, list[str]] = {
    "ask_shop": [
        "{shop_blurb}",
        "说到铺子里的货呀，{shop_blurb}",
        "来都来了，我给你透个底：{shop_blurb}",
        "买东西讲究个合适，{shop_blurb}",
        "今儿个货架上值得看看的是这些——{shop_blurb}",
        "你要是想挑点实用的或者好吃的，{shop_blurb}",
        "我这人就爱说实在话，{shop_blurb}",
        "看你也像会过日子的，{shop_blurb}",
    ],
    "ask_direction": [
        "{dir_blurb}",
        "问路算你问对人了！{dir_blurb}",
        "别急，路一点都不绕：{dir_blurb}",
        "我在这儿待久了闭着眼都能走——{dir_blurb}",
        "方向是这样的，{dir_blurb}",
        "要去那儿呀？{dir_blurb}",
        "给你指条最顺脚的路：{dir_blurb}",
        "记好了啊，{dir_blurb}",
    ],
    "chat_weather": [
        "{weather_blurb}",
        "说起天气，{weather_blurb}",
        "今天外头的光景嘛——{weather_blurb}",
        "你出门也感觉到了吧？{weather_blurb}",
        "咱们海湾这天气最是善变，不过眼下{weather_blurb}",
        "我正看天呢，{weather_blurb}",
    ],
    "chat_town_event": [
        "{event_blurb}",
        "说起镇上的新鲜事，{event_blurb}",
        "嘿，这你可问着了！{event_blurb}",
        "公告栏最近的热闹事儿嘛：{event_blurb}",
        "要我跟你八卦两句？{event_blurb}",
        "镇上今天也不太平淡，{event_blurb}",
    ],
    "ask_advice": [
        "{advice_blurb}",
        "问我经验呀？行，我教你几招：{advice_blurb}",
        "这个我有心得——{advice_blurb}",
        "新手最容易踩的坑我都替你避开了：{advice_blurb}",
        "说白了不复杂，记住这几点准行：{advice_blurb}",
        "听我一句劝，{advice_blurb}",
        "技巧嘛，三分诀窍七分练，{advice_blurb}",
        "别人不说的窍门我跟你说：{advice_blurb}",
    ],
}

# Casual / greet / thanks / farewell / self templates built per NPC x stage via voice + bodies
_NONSLOT_BODIES: dict[str, list[str]] = {
    "greet": [
        "今天气色看着真不错呀，瞧着就让人心里亮堂。",
        "来啦？今天这身打扮在太阳底下显得格外精神。",
        "我正想着你会不会出现呢，这不就说到曹操曹操到了。",
        "欢迎欢迎！今天想随便逛逛还是找点啥好玩的？",
        "一整天下来累不累？先在这儿透口气、喝口水歇歇脚。",
        "见到你真好，连空气里的风都变得轻快起来。",
        "今天日子舒心吧？我猜你今天准有好事发生。",
        "来，跟我在这儿站一会儿，看看人来人往也是很开心的。",
    ],
    "thanks": [
        "谢什么呀，举手之劳罢了！你满意我就最开心。",
        "客气啥！能帮到你我也高兴，下回有事照样来找我。",
        "你这孩子嘴真甜，一声谢谢说得我心里暖洋洋的。",
        "哎呀，咱们还用得着这么见外吗？你谢我，我也想谢谢你愿意来陪我说话呢。",
        "不用谢不用谢！咱们星湾的人就该互相照应着。",
        "哈哈，记着我的好就行，以后有好东西别忘了跟我分享哟！",
        "看你这么有礼貌我就放心啦，出门在外朋友多路好走嘛。",
    ],
    "farewell": [
        "好嘞，那你慢走！路上看着点脚下，有空常回来坐坐啊！",
        "这就要走啦？行，玩得开心最重要，下次再聊个痛快！",
        "回吧回吧，天晚了就早点歇着，我在这儿随时等你。",
        "拜拜咯！记得把随身小包收好，别落下东西，一路顺风！",
        "下次来提前跟我说一声呀，我给你留点好东西或者好茶！",
        "去吧去吧，正事要紧，咱们来日方长，后会有期！",
        "一路小心，走到广场记得看看鸽子们今天吃饱了没！",
    ],
}

_FAV_TAG_MAP: dict[str, list[str]] = {
    "花": ["花", "花束", "雏菊", "月季", "向日葵", "蒲公英", "鲜花", "花材"],
    "茶": ["茶", "乌龙", "红茶", "茶饮", "茶叶", "薄荷茶", "菊花茶"],
    "园艺": ["种子", "园艺", "苗", "花", "水壶", "铲", "菜"],
    "书": ["书", "画册", "书签", "明信片", "闲书"],
    "蔬菜": ["菜", "白菜", "番茄", "西红柿", "蔬菜", "青菜", "野菜"],
    "新鲜蔬菜": ["菜", "白菜", "番茄", "蔬菜", "青菜", "野菜", "薄荷"],
    "谷物": ["蛋", "奶", "面粉", "谷物", "面包", "玉米", "麦", "米"],
    "乡土点心": ["点心", "糕", "饼", "甜", "糖", "玉米", "红薯", "蛋"],
    "甜点": ["甜", "糖", "曲奇", "饼干", "蛋糕", "点心", "草莓", "果酱", "可可", "巧克力", "布丁"],
    "零食": ["零食", "糖", "饼干", "坚果", "果", "巧克力", "薯片", "糕"],
    "实惠好物": ["实用", "雨伞", "保温杯", "手电筒", "鱼竿", "抹布", "水壶", "工具", "实惠"],
    "奇物": ["奇物", "摆件", "挂件", "书签", "琥珀", "石头", "铜", "旧", "标本", "瓶"],
    "贝壳": ["贝壳", "海螺", "海玻璃", "海星", "月牙白贝壳"],
    "手作摆件": ["摆件", "手作", "陶", "花束", "风铃", "挂", "装饰", "猫"],
    "旧书": ["书", "画册", "书签", "旧", "手抄"],
    "鲜鱼": ["鱼", "鲈鱼", "鳕鱼", "鲫鱼", "海鱼"],
    "热汤": ["汤", "热", "可可", "拿铁", "美式", "奶茶", "姜"],
    "茶饮": ["茶", "乌龙", "红茶", "茶饮", "茶叶"],
    "咖啡": ["咖啡", "美式", "拿铁", "咖啡豆", "可可"],
    "精致甜点": ["甜点", "曲奇", "蛋糕", "饼干", "草莓", "果酱", "巧克力", "马卡龙", "布丁"],
    "糖果": ["糖", "糖果", "甜", "巧克力", "果冻", "棒棒糖"],
    "小玩意": ["小玩意", "小挂件", "摆件", "挂件", "奇物", "玻璃", "琥珀", "书签", "木", "明信片"],
    "旅行见闻": ["旅行", "明信片", "见闻", "地图", "邮票", "车票", "风景"],
    "画册": ["画册", "画", "速写", "书签", "明信片"],
    "风景": ["风景", "明信片", "海玻璃", "书签", "写生", "落日", "海景"],
    "特色小吃": ["特色小吃", "小吃", "特产", "苹果", "番茄", "草莓", "点心", "饼", "果"],
}


def _rel_stage(familiarity: float) -> str:
    if familiarity < 0.2:
        return "stranger"
    if familiarity < 0.5:
        return "familiar"
    return "close"


def _build_template_pool(npc_id: str, intent: str, stage: str) -> list[tuple[str, str]]:
    """Deterministic rich pool of (key, template) for (npc, intent, stage)."""
    voice = NPC_VOICE.get(npc_id) or NPC_VOICE["npc_laozhou"]
    openers = voice[stage]
    closers = _STAGE_CLOSERS[stage]
    templates: list[tuple[str, str]] = []
    if intent in _SLOT_BODIES:
        bodies = _SLOT_BODIES[intent]
        # 8 bodies x 4 openers / closers -> 24 unique templates
        for bi, body in enumerate(bodies):
            for oi in range(3):
                op = openers[(bi + oi) % len(openers)]
                cl = closers[(bi + oi) % len(closers)]
                # Put opener + body + short closer without breaking flow
                txt = f"{op}\n{body}" if len(op) >= 14 else f"{op}{body}"
                key = f"{intent}:{stage}:{bi}:{oi}"
                templates.append((key, txt))
        return templates
    if intent == "joke_casual":
        bodies = voice["casual"]
        for bi, body in enumerate(bodies):
            for oi in range(3):
                op = openers[(bi * 2 + oi) % len(openers)]
                key = f"{intent}:{stage}:{bi}:{oi}"
                templates.append((key, f"{op}\n{body}"))
        return templates
    if intent == "ask_about_self":
        base_self = voice["self_line"]
        bodies = [
            f"{base_self}（平时最喜欢的是：{{fav_str}}。）",
            f"说起我自己嘛，{base_self}你要是在我那儿淘到什么，记得来跟我聊聊！",
            f"{{name}}这名字你可能听别人喊过，{base_self}",
            f"呵呵，想了解我呀？{base_self}",
        ]
        for bi, body in enumerate(bodies):
            for oi in range(4):
                op = openers[(bi + oi) % len(openers)]
                key = f"{intent}:{stage}:{bi}:{oi}"
                templates.append((key, f"{op}\n{body}"))
        return templates
    bodies = _NONSLOT_BODIES.get(intent, _NONSLOT_BODIES["greet"])
    for bi, body in enumerate(bodies):
        for oi in range(4):
            op = openers[(bi + oi) % len(openers)]
            cl = closers[(bi + 2 * oi) % len(closers)]
            key = f"{intent}:{stage}:{bi}:{oi}"
            templates.append((key, f"{op}\n{body}{cl}"))
    return templates


# Prebuild pools lazily cached
_POOL_CACHE: dict[tuple[str, str, str], list[tuple[str, str]]] = {}


def _get_pool(npc_id: str, intent: str, stage: str) -> list[tuple[str, str]]:
    ck = (npc_id, intent, stage)
    if ck not in _POOL_CACHE:
        _POOL_CACHE[ck] = _build_template_pool(npc_id, intent, stage)
    return _POOL_CACHE[ck]


# ---------------------------------------------------------------------------
# Live data slot builders (read-only DB + weather calls; NO open tx)
# ---------------------------------------------------------------------------

def _build_shop_blurb(conn: Any, npc_row: Any, cur_npc_loc: str, rng: random.Random) -> str:
    shop_id = str(npc_row["shop_id"] or "").strip()
    target_shop = shop_id
    is_own_shop = bool(shop_id)
    if not is_own_shop:
        # NPCs without a shop recommend a real nearby shop's shelf
        r = conn.execute("SELECT shop_id FROM world_shops WHERE location_id=? LIMIT 1", (cur_npc_loc,)).fetchone()
        target_shop = str(r["shop_id"]) if r else "shop_grocery"
    rows = conn.execute("SELECT * FROM world_shop_stock WHERE shop_id=? ORDER BY rowid ASC", (target_shop,)).fetchall()
    if not rows and target_shop != "shop_grocery":
        target_shop = "shop_grocery"
        rows = conn.execute("SELECT * FROM world_shop_stock WHERE shop_id=? ORDER BY rowid ASC", (target_shop,)).fetchall()
    shop_row = conn.execute("SELECT name FROM world_shops WHERE shop_id=?", (target_shop,)).fetchone()
    shop_name = str(shop_row["name"] or target_shop) if shop_row else target_shop

    if not rows:
        return f"我们的店叫{shop_name}，货架这几天正在补货，过两天再来瞧瞧新鲜玩意儿吧。"
    deals = [r for r in rows if float(r["discount"] or 1.0) < 0.999]
    pool = deals if len(deals) >= 2 else rows
    picks = rng.sample(list(pool), 2) if len(pool) >= 2 else list(pool)
    parts: list[str] = []
    for r in picks:
        up = int(r["unit_price"])
        disc = float(r["discount"] or 1.0)
        eff = max(1, round(up * disc))
        nm = str(r["display_name"])
        if disc < 0.999:
            parts.append(f"{nm}（今天特价 {eff} 星贝，原价 {up} 星贝）")
        else:
            parts.append(f"{nm}（{eff} 星贝一份）")
    items_zh = "，还有".join(parts)
    if is_own_shop and target_shop == shop_id:
        return f"我们{shop_name}里现在正卖着{items_zh}，看中哪个直接买就行，价格童叟无欺。"
    return f"你要是想买点东西，可以逛逛{shop_name}，现在货架上有{items_zh}，都是实打实的好价钱。"


def _build_dir_blurb(conn: Any, message: str, npc_row: Any, state_row: Any, now_ts: float) -> str:
    from .world_engine import resolve_village_location, village_travel_minutes

    cur_layer = str(state_row["layer"] or "home")
    cur_loc = str(state_row["location_id"] or "home:room")
    npc_loc = npc_location_at(str(npc_row["npc_id"]), str(npc_row["location_id"]), now_ts, npc_row["work_hours_json"])

    mentioned = resolve_village_location(message or "")
    if mentioned == "home":
        return "回海畔阁楼的话，先走到海湾小广场（vil:plaza）找到月汐传送门旁边那条石阶小路，顺着往下走大约 10 分钟就到家门口啦。"
    if mentioned and mentioned.startswith("vil:"):
        target = mentioned
    else:
        # Default suggest nearest scenic spot or the portal
        target = "vil:plaza" if cur_loc != "vil:plaza" else "vil:beach"

    t_name = LOCATION_FULL_NAMES.get(target, str(target))
    t_short = target

    # Distance & compass from current position if in village else via plaza from home
    if cur_layer == "village" and cur_loc in LOCATION_FULL_NAMES:
        if cur_loc == target:
            base_dir = f"你现在就在{t_name}（{target}）里头啦，不用走多远，四处看看就是风景。"
        else:
            mins = village_travel_minutes(cur_loc, target)
            comp = compass_between(cur_loc, target)
            from .world_engine import VILLAGE_LOCATIONS
            direct_m = (VILLAGE_LOCATIONS.get(cur_loc, {}).get("adj") or {}).get(target)
            if direct_m:
                base_dir = f"从你现在所在的{LOCATION_FULL_NAMES.get(cur_loc, cur_loc)}往{comp}走就能到{t_name}（{target}），差不多 {mins} 分钟脚程。"
            else:
                via = "海湾小广场" if cur_loc != "vil:plaza" and target != "vil:plaza" else ""
                base_dir = f"{t_name}（{target}）在你现在的{comp}，大约 {mins} 分钟的路" + (f"，顺着指示牌往{via}方向走再拐过去最近。" if via else "，顺着石板路一直走就到。")
    else:
        mins = 10 + village_travel_minutes("vil:plaza", target)
        base_dir = f"从阁楼出来沿着石阶走到海湾小广场（约 10 分钟），再从小广场往{t_name}去，一共大约 {mins} 分钟路。"

    portal_txt = "哦对了，次元传送门就在海湾小广场（vil:plaza）正中央，广场编号 vil:plaza，想去远方旅行随时去那儿开启。"
    if target == "vil:plaza":
        portal_txt = f"次元传送门也在{t_name}（vil:plaza）的正中央，走到广场一眼就能看到那座发着微光的拱门。"
    return base_dir + portal_txt


def _build_weather_blurb(store: Any, now_ts: float) -> str:
    try:
        w = store.get_effective_weather(getattr(store, "guard_config", {}) or {}, now=now_ts)
        label = str(getattr(w, "weather_label", "") or "微风轻拂")
        lighting = str(getattr(w, "lighting_label", "") or "")
        temp = int(round(float(getattr(w, "temp_c", 18.0) or 18.0)))
        season = str(getattr(w, "season_zh", "") or "")
        desc = f"这会儿外头是{label}，气温大概 {temp} 摄氏度，{lighting or '光线柔和'}"
        if season:
            desc += f"，正是{season}天的光景"
        return desc + "。"
    except Exception:
        return "这会儿外头海风轻拂、光线柔和，是个适合散步的好天气。"


def _build_event_blurb(conn: Any, now_ts: float, interest: dict[str, Any] | None) -> str:
    rows = conn.execute(
        "SELECT title, location_id FROM world_events WHERE status IN ('open','active') AND (COALESCE(expires_at,0)<=0 OR expires_at>=?) ORDER BY started_at DESC LIMIT 6",
        (float(now_ts),),
    ).fetchall()
    if rows:
        picks = [rows[0]] + ([rows[1]] if len(rows) > 1 else [])
        segs = []
        for r in picks:
            loc = str(r["location_id"] or "")
            loc_zh = LOCATION_FULL_NAMES.get(loc, "全小镇都能参与") if loc else "全小镇都能参与"
            segs.append(f"「{r['title']}」（地点在{loc_zh}）")
        txt = "现在镇上正发生着这些好玩的事：" + "，还有".join(segs) + "，有兴趣可以去现场凑凑热闹。"
        if interest and interest.get("label"):
            txt += f"另外{interest['label']}。"
        return txt
    if interest and interest.get("label"):
        return f"公告栏上的大活动暂时告一段落啦，不过{interest['label']}，去做点小买卖也挺划算。"
    return "公告栏上今天暂时没贴出新的大活动，不过广场和海边的风物依然值得慢慢看。"


def _build_advice_blurb(message: str, interest: dict[str, Any] | None) -> str:
    m = message or ""
    if any(k in m for k in ("种", "菜", "浇水", "畦", "草莓", "番茄", "薄荷", "苗")):
        tips = []
        for c in CROPS[:4]:
            tips.append(f"{c['name']}（种子 {c['seed_price']} 星贝，约 {c['grow_hours']:g} 小时成熟）")
        return (
            f"种植最要紧的是先去农场种子铺（shop_seed，在半山花田农场 vil:farm）买种子。比如{'、'.join(tips)}。"
            "种下后每次浇水能缩短一成左右的生长时间（累计最多缩短两成），别把苗泡太涝；成熟了菜畦会变成 ripe，记得及时收获，亲手种的草莓和蔬菜都能直接吃，也能拿去卖。"
        )
    if any(k in m for k in ("钓", "鱼", "竿", "渔")):
        return (
            "钓鱼第一步得先有鱼竿——去集市街的日用百货小铺（shop_daily）买一根 75 星贝的鱼竿放随身包里。然后去月汐海滩（vil:beach）或旧渔港栈桥（vil:pier）调 fish 抛竿；"
            "抛下去后别急着拉，等 5 到 45 秒再收竿，最容易上钩；拉太早或磨叽超过 45 秒鱼就跑啦！"
        )
    if any(k in m for k in ("卖", "钱", "星贝", "赚", "穷", "攒")):
        bi_txt = f"今天还有收购热潮：{interest['label']}。" if interest and interest.get("label") else ""
        return (
            "想攒星贝的路子多着呢：去半山农场种草莓、番茄再卖出去，或者去公园、海滩、后山采集贝壳海玻璃和小野果，钓鱼得来的鲜鱼也能卖。"
            f"奇物小摆件送去奇物寄卖行估价最合适。{bi_txt}钱包有零花钱进账，省着点花准能攒下大件。"
        )
    if any(k in m for k in ("伞", "手电", "灯", "实用", "工具", "水壶")):
        return (
            "实用小工具都在集市街的日用百货小铺（shop_daily）：下雨天用雨伞（45 星贝）防淋湿，夜里去后山记得先手电照明（50 星贝）再采集，"
            "冷天带保温杯（55 星贝）喝口热水。工具放随身包里就能随时拿来用，都是实用操作不顶饱，可千万别当零食吃啦。"
        )
    return (
        "给你三条最实用的星湾生活小窍门：第一，手上有闲钱就去农场买种子种草莓或番茄，浇水能催熟一点，收获食材能吃也能卖；"
        "第二，海滩和后山的采集每隔一刻钟左右刷新一轮，转转就有惊喜；第三，百货铺的雨伞、手电筒和保温杯都很实用，背包里备上一件出门心里踏实。"
    )


def _is_favorite(item_row: Any, props: dict[str, Any], fav_tags: list[str]) -> bool:
    ip = props.get("item_profile") if isinstance(props.get("item_profile"), dict) else {}
    tags = [str(t) for t in (props.get("tags") or [])]
    aliases = [str(a) for a in (ip.get("display_aliases") or [])]
    parts = [
        str(item_row["display_name"] or ""), str(item_row["item_key"] or ""),
        str(props.get("category") or ""), str(ip.get("category") or ""),
        str(props.get("lore") or ""), " ".join(tags), " ".join(aliases),
    ]
    hay = " ".join(parts).lower()
    for fav in fav_tags:
        fv = str(fav or "").strip()
        if not fv:
            continue
        if fv in hay:
            return True
        for kw in _FAV_TAG_MAP.get(fv, [fv]):
            if kw and kw.lower() in hay:
                return True
    return False


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def talk_to_npc(
    store: Any,
    npc_id: str,
    message: str,
    gift_event_id: str = "",
    now: float | None = None,
) -> tuple[bool, str]:
    """Talk to (or give a gift to) a village NPC using local templates only.

    Returns (ok, text). 0 LLM calls, 0 network, writes only `world_npc_relations`
    (+ optional NPC gift batch deduction on `items_state` / `item_provenance`).
    """
    now_ts = float(now if now is not None else time.time())

    # Ensure brief / discounts / shelves exist before opening any dialog transaction
    we = store.world_engine() if hasattr(store, "world_engine") else None
    if we is None:
        from .world_engine import WorldEngine
        we = WorldEngine(store, getattr(store, "guard_config", {}) or {})
    try:
        we.ensure_daily_brief(now=now_ts)
    except Exception:
        pass
    try:
        # Settle arrival if transit timer expired at now_ts
        with store._lock:
            s0 = store._connect().execute("SELECT layer, location_id, in_transit_until FROM world_state WHERE id=1").fetchone()
        if s0 is not None and float(s0["in_transit_until"] or 0.0) > 0 and now_ts >= float(s0["in_transit_until"]):
            we.advance_world_time(now=now_ts)
    except Exception:
        pass

    with store._lock:
        conn = store._connect()
        npc_row = conn.execute("SELECT * FROM world_npcs WHERE npc_id=?", (str(npc_id or "").strip(),)).fetchone()
        if npc_row is None:
            npc_row = conn.execute("SELECT * FROM world_npcs WHERE name=?", (str(npc_id or "").strip(),)).fetchone()
        if npc_row is None:
            return False, "小镇居民名册里好像没有这个人……你可以去海湾小广场问问小满，她认识镇上所有人。"
        real_npc_id = str(npc_row["npc_id"])
        name = str(npc_row["name"] or "居民")
        npc_loc = npc_location_at(real_npc_id, str(npc_row["location_id"]), now_ts, npc_row["work_hours_json"])

        state_row = conn.execute("SELECT * FROM world_state WHERE id=1").fetchone()
        cur_layer = str(state_row["layer"] or "home") if state_row else "home"
        cur_loc = str(state_row["location_id"] or "home:room") if state_row else "home:room"
        iu = float(state_row["in_transit_until"] or 0.0) if state_row else 0.0
        if iu > now_ts:
            return False, f"你还在路上呢，还没走到地方，等安顿下来再找{name}聊天吧。"
        if not (cur_layer == "village" and cur_loc == npc_loc):
            usual_zh = LOCATION_FULL_NAMES.get(str(npc_row["location_id"]), str(npc_row["location_id"]))
            cur_zh = LOCATION_FULL_NAMES.get(npc_loc, npc_loc)
            where_hint = f"听说这会儿在{cur_zh}（{npc_loc}）附近活动" if npc_loc != str(npc_row["location_id"]) else f"去{usual_zh}（{npc_row['location_id']}）就能找到 TA"
            return False, f"{name}现在不在这儿（TA 通常在{usual_zh}（{npc_row['location_id']}）），{where_hint}，你可以按居民列表的位置去找找。"

        rel = conn.execute("SELECT * FROM world_npc_relations WHERE npc_id=?", (real_npc_id,)).fetchone()
        fam = float(rel["familiarity"] or 0.0) if rel else 0.0
        warmth = float(rel["warmth"] or 0.0) if rel else 0.0
        chat_count = int(rel["chat_count"] or 0) if rel else 0
        try:
            recent_keys = json.loads(rel["recent_line_keys_json"] or "[]") if rel else []
        except Exception:
            recent_keys = []
        if not isinstance(recent_keys, list):
            recent_keys = []

        fav_tags: list[str] = []
        try:
            fav_tags = [str(x) for x in (json.loads(npc_row["favorite_tags_json"] or "[]") or [])]
        except Exception:
            fav_tags = []

        # ---------------- Gift branch (gift_event_id priority) ----------------
        gref = str(gift_event_id or "").strip()
        intent = classify_intent(message, gift_event_id=gref)
        bridge = store.component_bridge()

        if intent == "give_gift":
            irow = conn.execute(
                "SELECT * FROM items_state WHERE (event_id=? OR item_id=?) AND status NOT IN ('consumed','archived','trashed') ORDER BY updated_at DESC LIMIT 1",
                (gref, gref),
            ).fetchone()
            if irow is None:
                return False, f"{name}笑着看你翻口袋：「想送我什么呀？我怎么没看见你手里的东西呢，是不是已经用掉或者放在别处啦？」"
            try:
                props = json.loads(irow["physical_props_json"] or "{}")
            except Exception:
                props = {}
            rem = max(0, int(props.get("servings_remaining", props.get("servings_total", 1)) or 0))
            if rem <= 0:
                return False, f"你手里这份「{irow['display_name']}」已经没有剩余份数了，换一份别的送给{name}吧。"
            gift_name = str(irow["display_name"] or "小礼物")
            liked = _is_favorite(irow, props, fav_tags)
            stage = _rel_stage(fam)
            pool_key = ("give_gift_loved" if liked else "give_gift_ok", real_npc_id)
            pool = _POOL_CACHE.get(pool_key)
            if pool is None:
                raw_lines = NPC_VOICE.get(real_npc_id, NPC_VOICE["npc_laozhou"])["gift_loved" if liked else "gift_ok"]
                pool = [(f"give_gift:{'loved' if liked else 'ok'}:{i}", ln) for i, ln in enumerate(raw_lines)]
                # Expand with stage openers for richer anti-repeat
                expanded: list[tuple[str, str]] = []
                for i, ln in enumerate(raw_lines):
                    for oi in range(3):
                        op = NPC_VOICE[real_npc_id][stage][(i + oi) % 6]
                        expanded.append((f"give_gift:{'loved' if liked else 'ok'}:{i}:{oi}", f"{op}{ln}"))
                pool = expanded
                _POOL_CACHE[pool_key] = pool

            avail = [(k, t) for (k, t) in pool if k not in recent_keys] or pool
            rng = random.Random(f"{real_npc_id}:{int(now_ts // 60)}:gift:{chat_count}:{gift_name}:{liked}")
            tkey, ttpl = rng.choice(avail)
            reply_body = ttpl.format(gift_name=gift_name)
            final_text = f"{name}：{reply_body}"

            new_fam = min(1.0, round(fam + (0.04 if liked else 0.025), 4))
            new_warm = min(1.0, round(warmth + (0.06 if liked else 0.025), 4))
            new_recent = (list(recent_keys) + [tkey])[-8:]
            last_summary = f"收下了你送的{gift_name[:18]}"

            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO world_npc_relations (npc_id, familiarity, warmth, chat_count, updated_at) VALUES (?,?,0,0,?)",
                    (real_npc_id, 0.0, now_ts),
                )
                new_rem = max(0, rem - 1)
                props["servings_remaining"] = new_rem
                bridge.settle_provenance_quantity_conn(conn, str(irow["item_id"]), 1, now_ts)

                # Sync stack_json count if present
                st_json_new = str(irow["stack_json"] or "")
                if st_json_new:
                    try:
                        from .item_components import ItemStack
                        st_obj = ItemStack.from_dict(json.loads(st_json_new))
                        st_json_new = json.dumps(st_obj.with_count(max(1, new_rem)).to_dict(), ensure_ascii=False)
                    except Exception:
                        pass

                new_status = "consumed" if new_rem <= 0 else str(irow["status"] or "seen")
                conn.execute(
                    "UPDATE items_state SET status=?, physical_props_json=?, stack_json=COALESCE(NULLIF(?, ''), stack_json), updated_at=? WHERE item_id=?",
                    (new_status, json.dumps(props, ensure_ascii=False), st_json_new, now_ts, str(irow["item_id"])),
                )
                if new_rem <= 0:
                    cur = conn.execute(
                        "UPDATE event_consumption SET status='consumed', consumed_at=?, consumed_action='given_to_npc' WHERE event_id=?",
                        (now_ts, str(irow["event_id"])),
                    )
                    if cur.rowcount == 0:
                        conn.execute(
                            "INSERT OR REPLACE INTO event_consumption (event_id, status, seen_count, consumed_at, consumed_action) VALUES (?, 'consumed', 0, ?, 'given_to_npc')",
                            (str(irow["event_id"]), now_ts),
                        )

                conn.execute(
                    """UPDATE world_npc_relations
                       SET familiarity=?, warmth=?, chat_count=chat_count+1, last_talk_summary=?, recent_line_keys_json=?, updated_at=?
                       WHERE npc_id=?""",
                    (new_fam, new_warm, last_summary, json.dumps(new_recent, ensure_ascii=False), now_ts, real_npc_id),
                )
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

            # Resolve matching thoughts outside transaction safely
            if rem - 1 <= 0:
                try:
                    store.resolve_matching_thoughts(source_event_id=str(irow["event_id"]), now=now_ts)
                except Exception:
                    pass
            return True, final_text

        # ---------------- Normal talk branch ----------------
        stage = _rel_stage(fam)
        pool = _get_pool(real_npc_id, intent, stage)
        avail = [(k, t) for (k, t) in pool if k not in recent_keys]
        if not avail:
            avail = pool

        rng = random.Random(f"{real_npc_id}:{int(now_ts // 60)}:{intent}:{chat_count}")

        # Compute buy_interest summary if available (from brief table directly, read-only)
        interest: dict[str, Any] | None = None
        try:
            from datetime import datetime as _dt
            dstr = _dt.fromtimestamp(now_ts).strftime("%Y-%m-%d")
            br = conn.execute("SELECT summary_json FROM world_daily_brief WHERE brief_date=?", (dstr,)).fetchone()
            if br:
                interest = json.loads(br["summary_json"] or "{}").get("buy_interest")
        except Exception:
            interest = None

        shop_blurb = _build_shop_blurb(conn, npc_row, npc_loc, rng) if intent == "ask_shop" else ""
        dir_blurb = _build_dir_blurb(conn, message, npc_row, state_row, now_ts) if intent == "ask_direction" else ""
        weather_blurb = _build_weather_blurb(store, now_ts) if intent == "chat_weather" else ""
        event_blurb = _build_event_blurb(conn, now_ts, interest) if intent == "chat_town_event" else ""
        advice_blurb = _build_advice_blurb(message, interest) if intent == "ask_advice" else ""
        fav_str = "、".join(fav_tags) if fav_tags else "花草阳光和小日子"

        chosen_key = ""
        reply_body = ""
        # Try a handful of candidates so formatted result differs from recent full lines if repeated
        cand_pool = list(avail)
        rng.shuffle(cand_pool)
        for key, tpl in cand_pool:
            body = tpl.format(
                shop_blurb=shop_blurb, dir_blurb=dir_blurb, weather_blurb=weather_blurb,
                event_blurb=event_blurb, advice_blurb=advice_blurb, self_blurb="",
                name=name, fav_str=fav_str,
            )
            chosen_key, reply_body = key, body
            break

        final_text = f"{name}：{reply_body}"
        new_fam = min(1.0, round(fam + 0.012, 4))
        new_recent = (list(recent_keys) + [chosen_key])[-8:]
        summary_zh = f"聊到了{INTENT_LABELS_ZH.get(intent, '生活趣事')}"

        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                "INSERT OR IGNORE INTO world_npc_relations (npc_id, familiarity, warmth, chat_count, updated_at) VALUES (?,0,0,0,?)",
                (real_npc_id, now_ts),
            )
            conn.execute(
                """UPDATE world_npc_relations
                   SET familiarity=?, chat_count=chat_count+1, last_talk_summary=?, recent_line_keys_json=?, updated_at=?
                   WHERE npc_id=?""",
                (new_fam, summary_zh, json.dumps(new_recent, ensure_ascii=False), now_ts, real_npc_id),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

        return True, final_text
