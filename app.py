import streamlit as st
import sqlite3
import pandas as pd
import altair as alt
import json
import re
import urllib.request
from io import BytesIO
from datetime import datetime

try:
    import qrcode
    HAS_QRCODE = True
except ImportError:
    HAS_QRCODE = False

try:
    from openai import OpenAI
    HAS_OPENAI = True
except ImportError:
    HAS_OPENAI = False

try:
    from streamlit_js_eval import get_geolocation
    HAS_JS_GEO = True
except ImportError:
    HAS_JS_GEO = False

# ==============================================================================
# 0. 页面基础配置与自定义 UI 样式 (对应评分表：可视化与 UI 设计)
# ==============================================================================
st.set_page_config(
    page_title="AI智能膳食与外卖决策系统",
    page_icon="🥗",
    layout="centered",
    initial_sidebar_state="collapsed"
)

st.markdown("""
<style>
    .dish-card {
        background-color: #FFFFFF;
        border-radius: 14px;
        padding: 16px 18px;
        margin-bottom: 12px;
        border: 1px solid #E6DEC8;
        box-shadow: 0 3px 10px rgba(96, 112, 82, 0.08);
    }
    .dish-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 6px;
    }
    .dish-title {
        font-size: 1.12rem;
        font-weight: 700;
        color: #2C3327;
    }
    .match-badge {
        background-color: #607052;
        color: #FEFAE0;
        padding: 3px 10px;
        border-radius: 20px;
        font-size: 0.82rem;
        font-weight: 600;
    }
    .merchant-sub {
        font-size: 0.88rem;
        color: #6B705C;
        margin-bottom: 8px;
    }
    .tag-pill {
        display: inline-block;
        background-color: #F2ECE1;
        color: #5C4D3C;
        padding: 2px 8px;
        border-radius: 6px;
        font-size: 0.78rem;
        margin-right: 6px;
        margin-bottom: 6px;
    }
    .ai-reason-box {
        background-color: #F9F5EB;
        border-left: 3px solid #B99471;
        padding: 9px 12px;
        border-radius: 6px;
        font-size: 0.88rem;
        color: #3E3A35;
        margin-top: 8px;
    }
    .advice-banner {
        background-color: #F4F7F0;
        border: 1px solid #C8D3BE;
        border-left: 5px solid #607052;
        border-radius: 10px;
        padding: 14px 16px;
        margin-top: 10px;
        margin-bottom: 14px;
        color: #2C3327;
        font-size: 0.92rem;
        line-height: 1.6;
    }
</style>
""", unsafe_allow_html=True)

DB_PATH = "diet_dss_v3.db"

# ==============================================================================
# 1. 数据层 (SQLite 四张核心表：用户表、膳食外卖库、收藏表、历史记录表)
# ==============================================================================
def get_conn():
    return sqlite3.connect(DB_PATH, check_same_thread=False)

def init_db():
    with get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                gender TEXT,
                age INTEGER,
                height_cm REAL,
                weight_kg REAL,
                occupation TEXT,
                exercise_habit TEXT,
                diet_goal TEXT,
                dining_mode TEXT,
                bmr REAL,
                tdee REAL,
                target_calories REAL,
                updated_at TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS food_items (
                item_id INTEGER PRIMARY KEY AUTOINCREMENT,
                mode TEXT NOT NULL,
                source_name TEXT NOT NULL,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                rating REAL NOT NULL,
                base_distance_km REAL NOT NULL,
                base_time_min INTEGER NOT NULL,
                price REAL NOT NULL,
                calories INTEGER NOT NULL,
                carbs_g INTEGER NOT NULL,
                protein_g INTEGER NOT NULL,
                fat_g INTEGER NOT NULL,
                tags TEXT NOT NULL,
                detail_guide TEXT NOT NULL,
                is_spicy INTEGER DEFAULT 0,
                is_warm INTEGER DEFAULT 1,
                is_seafood INTEGER DEFAULT 0
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS favorites (
                fav_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                item_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(user_id, item_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS history_logs (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                dining_mode TEXT NOT NULL,
                diet_goal TEXT NOT NULL,
                scene_info TEXT NOT NULL,
                bmr REAL NOT NULL,
                tdee REAL NOT NULL,
                target_calories REAL NOT NULL,
                recommended_titles TEXT NOT NULL,
                ai_advice TEXT NOT NULL
            )
        """)

        cursor.execute("SELECT COUNT(*) FROM food_items")
        if cursor.fetchone()[0] == 0:
            seed_items = [
                # --- 模式一：点外卖（周边商家菜品） ---
                ("点外卖", "轻谷集·能量轻食社", "轻食减脂", "香煎鸡胸肉藜麦温沙拉", 4.9, 0.6, 22, 26.8, 385, 34, 38, 9, "低卡高蛋白,饱腹感强,少油轻盐", "美团/饿了么搜【轻谷集】，备注油醋汁分装更控卡", 0, 1, 0),
                ("点外卖", "膳小暖·慢熬养生粥铺", "暖胃汤粥", "山药红枣瘦肉粥+蒸南瓜套餐", 4.8, 0.5, 20, 19.9, 340, 52, 18, 5, "温补暖胃,生理期友好,清淡易消化", "美团/饿了么搜【膳小暖】，温热送达适合肠胃敏感期", 0, 1, 0),
                ("点外卖", "湘当爱·小碗蒸菜", "中式快餐", "清蒸鲈鱼+蒜蓉西兰花+紫米饭", 4.7, 0.8, 23, 26.5, 435, 44, 36, 11, "蒸制锁鲜,几乎无油,减脂塑型优选", "美团/饿了么搜【湘当爱蒸菜】，粗细粮搭配控糖佳", 0, 1, 1),
                ("点外卖", "一碗好汤·原味瓦罐汤", "暖胃汤粥", "虫草花乌鸡汤+杂粮饭", 4.8, 0.8, 25, 25.5, 430, 42, 32, 13, "高蛋白滋补,温热暖身,养生推荐", "美团/饿了么搜【一碗好汤】，滋补不油腻", 0, 1, 0),
                ("点外卖", "绿野仙踪·波奇饭实验室", "轻食减脂", "炙烤三文鱼牛油果波奇饭", 4.9, 1.1, 28, 34.0, 460, 45, 29, 16, "优质Omega-3,塑型优选,营养均衡", "美团/饿了么搜【绿野仙踪波奇】，优质不饱和脂肪酸", 0, 0, 1),
                ("点外卖", "粤记烧腊·港式茶餐厅", "中式快餐", "白切鸡腿双拼时蔬饭(去皮)", 4.8, 1.2, 29, 26.0, 540, 58, 39, 14, "高蛋白低脂,增肌增重友军,原汁原味", "美团/饿了么搜【粤记烧腊】，备注鸡肉去皮减掉一半脂肪", 0, 1, 0),
                ("点外卖", "麦田厨房·意面简餐", "日韩西式", "黑椒嫩牛柳全麦意面", 4.7, 1.3, 30, 27.0, 510, 56, 33, 14, "慢碳水,低GI控糖,运动后补充", "美团/饿了么搜【麦田厨房】，全麦面条升糖慢", 0, 1, 0),
                ("点外卖", "云滇过桥米线", "面食粉类", "原味土鸡汤过桥米线", 4.8, 0.4, 18, 18.5, 490, 64, 24, 13, "出餐极快,汤鲜味美,清淡暖胃", "美团/饿了么搜【云滇米线】，出餐速度快适合赶时间", 0, 1, 0),
                ("点外卖", "霸王麻辣烫(骨汤版)", "中式快餐", "自选高蛋白减脂麻辣烫(菌菇清汤)", 4.5, 0.6, 21, 21.0, 420, 35, 34, 12, "自由搭配,多蔬少碳,清汤控卡", "美团/饿了么搜【霸王麻辣烫】，推荐选魔芋丝+鸡胸+娃娃菜", 0, 1, 0),
                ("点外卖", "川香小馆·现炒盖饭", "中式快餐", "农家小炒肉盖饭(少油微辣)", 4.7, 0.9, 26, 22.0, 680, 76, 28, 26, "现炒锅气,高热量饱腹,增重推荐", "美团/饿了么搜【川香小馆】，适合高消耗日或增重人群", 1, 1, 0),
                ("点外卖", "东京食堂·日式照烧", "日韩西式", "日式照烧巴沙鱼排定食", 4.8, 1.4, 31, 28.0, 470, 50, 35, 12, "无刺高蛋白,少油煎烤,口感嫩滑", "美团/饿了么搜【东京食堂】，优质白肉蛋白", 0, 1, 1),
                ("点外卖", "鲜榨能量站·果蔬轻饮", "健康饮品", "羽衣甘蓝奇亚籽酸奶昔(0蔗糖)", 4.9, 0.5, 16, 16.0, 210, 24, 11, 6, "高膳食纤维,促代谢,控糖加餐", "美团/饿了么搜【鲜榨能量站】，适合下午茶或加餐", 0, 0, 0),

                # --- 模式二：自己做饭（健康减脂/塑型/养生/增重食谱） ---
                ("自己做饭", "15分钟快手减脂餐", "轻食减脂", "香煎黑椒鸡胸肉配西兰花糙米饭", 4.9, 0.0, 15, 14.5, 410, 42, 40, 8, "高蛋白低脂,食材常见,宿舍电煮锅可做", "食材：鸡胸肉150g、西兰花100g、熟糙米120g。做法：鸡胸肉切片用生抽黑椒腌10分钟少油煎熟，西兰花焯水摆盘即可。", 0, 1, 0),
                ("自己做饭", "暖胃养生食疗方", "暖胃汤粥", "红枣枸杞山药小米粥 + 水煮蛋", 4.9, 0.0, 25, 8.5, 360, 56, 16, 7, "健脾养胃,生理期温补,低成本易操作", "食材：小米50g、铁棍山药80g、红枣3颗、鸡蛋1个。做法：所有食材洗净入锅煮20分钟至粘稠，搭配白煮蛋补充蛋白。", 0, 1, 0),
                ("自己做饭", "运动塑型高蛋白餐", "日韩西式", "番茄滑蛋巴沙鱼柳豆腐煲", 4.8, 0.0, 18, 16.0, 395, 22, 42, 13, "高蛋白低碳,酸甜开胃,鲜嫩无刺", "食材：巴沙鱼150g、嫩豆腐150g、番茄2个、鸡蛋1个。做法：番茄炒出汁加水煮开，下豆腐和鱼片煮5分钟，淋入蛋液焖熟。", 0, 1, 1),
                ("自己做饭", "增重增肌能量餐", "中式快餐", "土豆胡萝卜炖牛肉盖藜麦饭", 4.9, 0.0, 30, 22.0, 620, 68, 44, 16, "优质红肉补铁,碳蛋双高,扎实饱腹", "食材：牛腩180g、土豆100g、胡萝卜60g、藜麦饭150g。做法：牛腩焯水后与土豆胡萝卜炖煮25分钟，少盐调味淋在杂粮饭上。", 0, 1, 0),
                ("自己做饭", "10分钟极简懒人餐", "轻食减脂", "金枪鱼牛油果全麦开放三明治", 4.7, 0.0, 10, 15.0, 430, 38, 28, 17, "免开火零油烟,优质脂肪,上班族首选", "食材：全麦面包2片、水浸金枪鱼罐头80g、牛油果半颗、生菜。做法：牛油果压泥抹在全麦吐司上，铺上金枪鱼和生菜即可。", 0, 0, 1),
                ("自己做饭", "清淡低卡晚间食谱", "暖胃汤粥", "菌菇虾仁冬瓜低脂汤面", 4.8, 0.0, 15, 13.5, 350, 45, 26, 5, "超低脂肪,利水消肿,晚餐无负担", "食材：鲜虾仁100g、冬瓜120g、海鲜菇50g、荞麦面60g。做法：菌菇虾仁炒香加水煮沸，放入冬瓜片和荞麦面煮熟，撒葱花出锅。", 0, 1, 1),
                ("自己做饭", "经典减脂家常菜", "中式快餐", "无油版番茄炒蛋 + 蒜蓉油麦菜", 4.7, 0.0, 12, 9.0, 320, 28, 19, 12, "极简入门,零失败率,维生素丰富", "食材：鸡蛋2个、番茄2个、油麦菜150g。做法：不粘锅少量喷油炒蛋盛出，番茄炒出沙后回锅混合，另起水焯烫油麦菜淋少许蚝油。", 0, 1, 0),
                ("自己做饭", "养生抗炎轻食碗", "轻食减脂", "南瓜贝贝煎鸡腿肉温拌碗", 4.8, 0.0, 22, 16.5, 450, 46, 34, 13, "慢碳水抗炎,口感香甜,满足感强", "食材：去皮鸡腿肉150g、贝贝南瓜150g、羽衣甘蓝。做法：南瓜切块微波炉高火5分钟熟透，鸡腿肉切丁少油煎熟，加黑椒海盐拌匀。", 0, 1, 0)
            ]
            cursor.executemany("""
                INSERT INTO food_items (
                    mode, source_name, category, title, rating, base_distance_km, base_time_min,
                    price, calories, carbs_g, protein_g, fat_g, tags, detail_guide,
                    is_spicy, is_warm, is_seafood
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, seed_items)
        conn.commit()

def save_user_and_history(
    user_id, gender, age, height_cm, weight_kg, occupation, exercise_habit,
    diet_goal, dining_mode, scene_info, bmr, tdee, target_cal, rec_titles, ai_advice
):
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO users (
                user_id, gender, age, height_cm, weight_kg, occupation,
                exercise_habit, diet_goal, dining_mode, bmr, tdee, target_calories, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id, gender, age, height_cm, weight_kg, occupation,
            exercise_habit, diet_goal, dining_mode, bmr, tdee, target_cal, now_str
        ))
        conn.execute("""
            INSERT INTO history_logs (
                user_id, created_at, dining_mode, diet_goal, scene_info,
                bmr, tdee, target_calories, recommended_titles, ai_advice
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id, now_str, dining_mode, diet_goal, scene_info,
            bmr, tdee, target_cal, rec_titles, ai_advice
        ))
        conn.commit()

def toggle_favorite(user_id, item_id):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT fav_id FROM favorites WHERE user_id=? AND item_id=?", (user_id, item_id))
        row = cur.fetchone()
        if row:
            cur.execute("DELETE FROM favorites WHERE fav_id=?", (row[0],))
            conn.commit()
            return False
        else:
            cur.execute(
                "INSERT INTO favorites (user_id, item_id, created_at) VALUES (?, ?, ?)",
                (user_id, item_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            )
            conn.commit()
            return True

def get_user_favorites(user_id):
    with get_conn() as conn:
        query = """
            SELECT f_item.*, fav.created_at as fav_time
            FROM favorites fav
            JOIN food_items f_item ON fav.item_id = f_item.item_id
            WHERE fav.user_id = ?
            ORDER BY fav.fav_id DESC
        """
        return pd.read_sql_query(query, conn, params=(user_id,))

def get_user_history(user_id):
    with get_conn() as conn:
        return pd.read_sql_query(
            "SELECT * FROM history_logs WHERE user_id = ? ORDER BY log_id DESC LIMIT 20",
            conn, params=(user_id,)
        )

# ==============================================================================
# 2. 地理位置解析 & 业务逻辑层 (GPS逆地理编码 + 异常校验 + BMR/TDEE + DSS评分)
# ==============================================================================
@st.cache_data(ttl=600, show_spinner=False)
def reverse_geocode_coords(lat: float, lon: float) -> str:
    """将真实GPS经纬度转换为中文地址描述（超时自动降级，不影响演示速度）"""
    try:
        url = f"https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat={lat}&lon={lon}&accept-language=zh-CN"
        req = urllib.request.Request(url, headers={"User-Agent": "MIS-Diet-DSS-StudentProject/1.0"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            addr = data.get("address", {})
            city = addr.get("city") or addr.get("town") or addr.get("state") or ""
            district = addr.get("county") or addr.get("suburb") or addr.get("district") or ""
            road = addr.get("road") or addr.get("neighbourhood") or addr.get("amenity") or ""
            loc_str = "".join([x for x in [city, district, road] if x])
            if loc_str:
                return f"{loc_str}附近"
    except Exception:
        pass
    return f"实时GPS定位点 ({lat:.4f}°N, {lon:.4f}°E)"

def validate_user_inputs(age, height_cm, weight_kg, budget, is_custom_occ=False, custom_occ_text=""):
    """输入合法性校验：防止负数、零值及异常极值导致系统报错"""
    errors = []
    if height_cm is None or height_cm <= 0:
        errors.append("身高不能为负数或 0（请填写如 165 的有效正数）")
    elif height_cm < 80 or height_cm > 250:
        errors.append("身高数值超出常规生理范围（80~250 cm），请核对")

    if weight_kg is None or weight_kg <= 0:
        errors.append("体重不能为负数或 0（请填写如 55 的有效正数）")
    elif weight_kg < 25 or weight_kg > 300:
        errors.append("体重数值超出常规生理范围（25~300 kg），请核对")

    if age is None or age <= 0 or age > 120:
        errors.append("年龄必须为 1~120 之间的有效正整数")

    if budget is None or budget <= 0:
        errors.append("预算金额不能为负数或 0")

    if is_custom_occ and not custom_occ_text.strip():
        errors.append("您选择了【其他（请自定义输入）】职业，请在下方输入框填写具体职业或活动状态")

    return errors

def calculate_metabolism_and_macros(gender, age, height_cm, weight_kg, occupation, exercise_habit, diet_goal):
    """
    计算 BMR 基础代谢与 TDEE 每日总消耗，
    并根据【减脂 / 塑型 / 养生 / 增重 / 维持当前状态】拆解三大营养素热量分配
    """
    if gender == "女性":
        bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age - 161
    else:
        bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age + 5
    bmr = round(bmr, 0)

    # 职业活动系数（支持自定义职业智能识别）
    if occupation == "学生 / 办公室久坐":
        occ_factor = 1.20
    elif occupation == "教师 / 站立服务岗":
        occ_factor = 1.35
    elif occupation == "户外 / 体力劳动岗":
        occ_factor = 1.55
    else:
        if any(k in occupation for k in ["体力", "建筑", "快递", "外卖", "搬运", "教练", "户外"]):
            occ_factor = 1.50
        elif any(k in occupation for k in ["站立", "服务", "医护", "护士", "销售", "老师", "教师"]):
            occ_factor = 1.35
        else:
            occ_factor = 1.25

    ex_bonus = {
        "几乎不运动": 0.00,
        "每周运动 1-2 次（轻度）": 0.12,
        "每周运动 3-5 次（中度）": 0.25,
        "每周运动 6 次以上（高强度）": 0.40
    }.get(exercise_habit, 0.0)

    tdee = round(bmr * (occ_factor + ex_bonus), 0)

    # 根据五大核心健康/体型目标设定目标摄入与营养素占比
    if diet_goal == "减脂":
        target_cal = max(round(bmr * 0.95, 0), tdee - 400)
        ratios = {"碳水化合物": 0.40, "蛋白质": 0.35, "脂肪": 0.25}
    elif diet_goal == "塑型":
        target_cal = max(bmr, tdee - 150)
        ratios = {"碳水化合物": 0.45, "蛋白质": 0.30, "脂肪": 0.25}
    elif diet_goal == "增重":
        target_cal = tdee + 350
        ratios = {"碳水化合物": 0.50, "蛋白质": 0.25, "脂肪": 0.25}
    elif diet_goal == "养生":
        target_cal = tdee
        ratios = {"碳水化合物": 0.50, "蛋白质": 0.22, "脂肪": 0.28}
    else:  # 维持当前状态
        target_cal = tdee
        ratios = {"碳水化合物": 0.48, "蛋白质": 0.25, "脂肪": 0.27}

    carb_kcal = round(target_cal * ratios["碳水化合物"])
    prot_kcal = round(target_cal * ratios["蛋白质"])
    fat_kcal = round(target_cal * ratios["脂肪"])

    macro_df = pd.DataFrame([
        {"营养素": "碳水化合物", "热量(kcal)": carb_kcal, "克数(g)": round(carb_kcal / 4, 1), "占比": f"{int(ratios['碳水化合物']*100)}%"},
        {"营养素": "蛋白质", "热量(kcal)": prot_kcal, "克数(g)": round(prot_kcal / 4, 1), "占比": f"{int(ratios['蛋白质']*100)}%"},
        {"营养素": "脂肪", "热量(kcal)": fat_kcal, "克数(g)": round(fat_kcal / 9, 1), "占比": f"{int(ratios['脂肪']*100)}%"},
    ])

    return int(bmr), int(tdee), int(target_cal), macro_df

LOCATION_OFFSETS = {
    "📍 校东门生活区（备用定位）": {"dist_factor": 1.0, "time_add": 0, "coords": "30.6752°N, 104.1421°E"},
    "📍 图书馆 / 教学楼南区": {"dist_factor": 1.25, "time_add": 4, "coords": "30.6789°N, 104.1395°E"},
    "📍 研究生公寓北区": {"dist_factor": 0.85, "time_add": -2, "coords": "30.6815°N, 104.1450°E"},
    "📍 科创园区写字楼A座": {"dist_factor": 1.4, "time_add": 6, "coords": "30.6710°N, 104.1512°E"},
}

def filter_and_score_items(
    dining_mode, location_choice, real_coords, taste_prefs, restrictions,
    max_budget, max_time, body_status, diet_goal, target_cal, excluded_ids
):
    with get_conn() as conn:
        df = pd.read_sql_query("SELECT * FROM food_items WHERE mode = ?", conn, params=(dining_mode,))

    # 动态计算定位距离与耗时（支持真实 GPS 坐标微调 + 预设地点切换）
    if dining_mode == "点外卖":
        if location_choice == "📡 获取手机/浏览器实时真实定位 (GPS)" and real_coords:
            lat, lon = real_coords
            # 基于真实经纬度产生确定性微调因子，模拟真实GPS周边商圈分布
            geo_seed = abs(int((lat * 1000 + lon * 1000) % 20)) / 100.0
            df["distance_km"] = (df["base_distance_km"] * (0.9 + geo_seed)).round(2)
            df["est_time_min"] = (df["base_time_min"] + int(geo_seed * 12)).clip(lower=12)
        else:
            offset = LOCATION_OFFSETS.get(location_choice, {"dist_factor": 1.0, "time_add": 0})
            df["distance_km"] = (df["base_distance_km"] * offset["dist_factor"]).round(2)
            df["est_time_min"] = (df["base_time_min"] + offset["time_add"]).clip(lower=12)
    else:
        df["distance_km"] = 0.0
        df["est_time_min"] = df["base_time_min"]

    # 硬性约束过滤
    df = df[~df["item_id"].isin(excluded_ids)]
    df = df[df["price"] <= max_budget]
    df = df[df["est_time_min"] <= max_time]

    if "忌辛辣" in restrictions:
        df = df[df["is_spicy"] == 0]
    if "忌海鲜鱼虾" in restrictions:
        df = df[df["is_seafood"] == 0]
    if "避免生冷" in restrictions or body_status == "生理期 / 肠胃敏感":
        df = df[df["is_warm"] == 1]

    if df.empty:
        return df

    ideal_meal_cal = target_cal * 0.38

    scores = []
    for _, row in df.iterrows():
        rating_score = (row["rating"] / 5.0) * 22.0
        time_score = max(0, (1 - row["est_time_min"] / max(max_time, 1)) * 18.0)
        budget_score = max(0, (1 - row["price"] / max(max_budget, 1)) * 15.0)

        cal_diff_ratio = abs(row["calories"] - ideal_meal_cal) / max(ideal_meal_cal, 1)
        goal_score = max(5.0, 25.0 * (1 - min(cal_diff_ratio, 1.0)))

        if diet_goal == "减脂" and row["calories"] <= 450 and row["protein_g"] >= 25:
            goal_score += 6.0
        elif diet_goal == "塑型" and row["protein_g"] >= 30:
            goal_score += 6.0
        elif diet_goal == "增重" and row["calories"] >= 500:
            goal_score += 6.0
        elif diet_goal == "养生" and row["is_warm"] == 1 and row["is_spicy"] == 0:
            goal_score += 6.0
        elif diet_goal == "维持当前状态" and 380 <= row["calories"] <= 560:
            goal_score += 6.0

        if body_status == "生理期 / 肠胃敏感" and row["is_warm"] == 1 and row["is_spicy"] == 0:
            goal_score += 5.0

        taste_score = 6.0
        if taste_prefs:
            if row["category"] in taste_prefs:
                taste_score += 9.0
            elif any(t in row["tags"] for t in taste_prefs):
                taste_score += 6.0

        if row["category"] == "健康饮品" and "健康饮品" not in taste_prefs:
            goal_score -= 12.0

        total = min(99.5, round(rating_score + time_score + budget_score + goal_score + taste_score, 1))
        scores.append(total)

    df["dss_score"] = scores
    return df.sort_values(by="dss_score", ascending=False).reset_index(drop=True)

# ==============================================================================
# 3. AI 大模型推理层 (支持接入真实 LLM API + 本地智能决策双引擎兜底)
# ==============================================================================
def generate_ai_plan_and_reasons(candidates_df, profile_ctx, macro_df, api_key="", base_url="", model_name=""):
    top_df = candidates_df.head(4).copy()

    if HAS_OPENAI and api_key.strip():
        try:
            client = OpenAI(
                api_key=api_key.strip(),
                base_url=base_url.strip() or "https://api.deepseek.com"
            )
            items_info = top_df[["item_id", "source_name", "title", "price", "calories", "protein_g", "est_time_min"]].to_dict(orient="records")
            prompt = f"""
你是专业AI健康膳食顾问。根据用户代谢数据和候选餐品，给出：
1)一段80字以内的整体营养与运动饮食建议（结合BMR {profile_ctx['bmr']}kcal、TDEE {profile_ctx['tdee']}kcal及{profile_ctx['diet_goal']}目标）；
2)为每个候选餐品写一句40字以内的推荐解读。
用户画像：{json.dumps(profile_ctx, ensure_ascii=False)}
候选列表：{json.dumps(items_info, ensure_ascii=False)}
严格返回JSON：{{"overall_advice": "...", "items": [{{"item_id": 1, "reason": "..."}}]}}
"""
            resp = client.chat.completions.create(
                model=model_name.strip() or "deepseek-chat",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.4,
                timeout=15
            )
            raw = re.sub(r"^```json\s*|\s*```$", "", resp.choices[0].message.content.strip(), flags=re.MULTILINE)
            data = json.loads(raw)
            reason_map = {int(x["item_id"]): x["reason"] for x in data.get("items", [])}
            if data.get("overall_advice") and reason_map:
                top_df["ai_reason"] = top_df["item_id"].map(lambda i: reason_map.get(i, "营养结构契合当前代谢目标。"))
                return data["overall_advice"], top_df, "🤖 大模型实时推理引擎"
        except Exception:
            st.toast("外部API响应超时或配置未生效，已无缝切换本地DSS智能引擎", icon="⚡")

    goal_tips = {
        "减脂": f"您的每日总消耗（TDEE）约为 **{profile_ctx['tdee']} kcal**，建议制造约 400 kcal 温和热量缺口，将全天摄入控制在 **{profile_ctx['target_cal']} kcal** 左右（单餐约 {int(profile_ctx['target_cal']*0.38)} kcal），优先保证高蛋白以防肌肉流失。",
        "塑型": f"结合您的运动习惯与 **{profile_ctx['tdee']} kcal** 的日均消耗，建议每日摄入 **{profile_ctx['target_cal']} kcal**，提高优质蛋白与慢碳水比例，有助于提升肌肉线条与运动恢复。",
        "养生": f"您的基础代谢为 **{profile_ctx['bmr']} kcal**，日常总消耗 **{profile_ctx['tdee']} kcal**。建议保持热量收支平衡（约 **{profile_ctx['target_cal']} kcal/天**），三餐规律、温热清淡，减少高油高糖刺激。",
        "增重": f"为实现健康增重，建议在您 **{profile_ctx['tdee']} kcal** 的日消耗基础上盈余约 350 kcal，每日摄入 **{profile_ctx['target_cal']} kcal**，注重优质碳水与高蛋白密度食物搭配。",
        "维持当前状态": f"您的基础代谢为 **{profile_ctx['bmr']} kcal**，每日总消耗（TDEE）为 **{profile_ctx['tdee']} kcal**。为维持当前理想体重与体能状态，建议每日摄入约 **{profile_ctx['target_cal']} kcal**，保持碳水、蛋白与脂肪的均衡结构。"
    }
    overall_advice = goal_tips.get(profile_ctx["diet_goal"], "")
    if profile_ctx["body_status"] == "生理期 / 肠胃敏感":
        overall_advice += " 检测到当前处于【生理期/肠胃敏感】状态，已自动为您过滤生冷与辛辣刺激食物，优先匹配温热易消化餐品。"

    reasons = []
    for _, row in top_df.iterrows():
        if profile_ctx["dining_mode"] == "点外卖":
            reasons.append(
                f"热量 {row['calories']} kcal（含蛋白 {row['protein_g']}g），契合【{profile_ctx['diet_goal']}】目标；距当前定位 {row['distance_km']}km，预计 {row['est_time_min']} 分钟送达，¥{row['price']} 在预算内。"
            )
        else:
            reasons.append(
                f"自制低负担食谱，热量约 {row['calories']} kcal（蛋白质 {row['protein_g']}g），烹饪仅需 {row['est_time_min']} 分钟，食材成本约 ¥{row['price']}。"
            )
    top_df["ai_reason"] = reasons
    return overall_advice, top_df, "🧠 DSS多属性决策规则引擎"

# ==============================================================================
# 4. 二维码生成辅助工具
# ==============================================================================
def make_qr_image(url: str):
    if not HAS_QRCODE or not url.strip():
        return None
    qr = qrcode.QRCode(version=1, box_size=8, border=2)
    qr.add_data(url.strip())
    qr.make(fit=True)
    img = qr.make_image(fill_color="#2C3327", back_color="#FAF7F2")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()

# ==============================================================================
# 5. 前端展示层 (Streamlit UI)
# ==============================================================================
init_db()

if "user_id" not in st.session_state:
    st.session_state.user_id = "student_demo_01"
if "excluded_ids" not in st.session_state:
    st.session_state.excluded_ids = []

with st.sidebar:
    st.header("📱 现场扫码演示入口")
    st.caption("部署云端后粘贴网址，即可生成手机扫码体验二维码：")
    demo_url = st.text_input(
        "当前访问链接 (URL)",
        value="https://ai-diet-dss-rsajcfetftzgyggbtkjn9c.streamlit.app"
    )
    qr_bytes = make_qr_image(demo_url)
    if qr_bytes:
        st.image(qr_bytes, caption="微信/浏览器扫码体验", width=180)

    st.divider()
    st.header("⚙️ AI 大模型接口配置（可选）")
    st.caption("留空自动启用本地 DSS 决策引擎，保证答辩零延迟。")
    api_key = st.text_input("API Key (DeepSeek/千问/OpenAI)", type="password", placeholder="sk-...")
    base_url = st.text_input("Base URL", value="https://api.deepseek.com")
    model_name = st.text_input("模型名称", value="deepseek-chat")

    if st.button("🔄 重置本次排斥列表", use_container_width=True):
        st.session_state.excluded_ids = []
        st.rerun()

st.title("🥗 AI智能膳食与外卖决策系统")
st.caption("个人代谢分析（BMR/TDEE） · 真实GPS定位外卖与健康食谱推荐 · MIS课程项目原型")

tab_main, tab_fav, tab_hist, tab_arch = st.tabs([
    "🎯 智能评估与推荐",
    "❤️ 我的收藏夹",
    "🕒 历史测算记录",
    "📊 系统架构与数据库"
])

# ------------------------------------------------------------------------------
# Tab 1: 分组表单输入 -> 异常校验 -> BMR/TDEE可视化 -> 双模式推荐
# ------------------------------------------------------------------------------
with tab_main:
    # === 分组一：基础身体信息 ===
    with st.container(border=True):
        st.subheader("1️⃣ 基础身体信息")
        col_b1, col_b2, col_b3, col_b4 = st.columns(4)
        with col_b1:
            gender = st.selectbox("性别", ["女性", "男性"])
        with col_b2:
            age = st.number_input("年龄 (岁)", value=21, step=1)
        with col_b3:
            height_cm = st.number_input("身高 (cm)", value=165.0, step=1.0, format="%.1f")
        with col_b4:
            weight_kg = st.number_input("体重 (kg)", value=54.0, step=0.5, format="%.1f")

        col_b5, col_b6 = st.columns(2)
        with col_b5:
            occ_choice = st.selectbox(
                "职业与日常活动",
                ["学生 / 办公室久坐", "教师 / 站立服务岗", "户外 / 体力劳动岗", "其他（请自定义输入）"]
            )
            is_custom_occ = (occ_choice == "其他（请自定义输入）")
            custom_occ_text = ""
            if is_custom_occ:
                custom_occ_text = st.text_input(
                    "请输入具体职业或日常活动状态",
                    placeholder="例如：自由职业 / 居家学习 / 医护轮班..."
                )
            occupation = custom_occ_text.strip() if is_custom_occ else occ_choice

        with col_b6:
            exercise_habit = st.selectbox(
                "每周运动习惯",
                ["每周运动 1-2 次（轻度）", "几乎不运动", "每周运动 3-5 次（中度）", "每周运动 6 次以上（高强度）"]
            )

    # === 分组二：饮食目标与就餐模式 ===
    with st.container(border=True):
        st.subheader("2️⃣ 饮食目标与就餐方式")
        col_g1, col_g2, col_g3 = st.columns(3)
        with col_g1:
            diet_goal = st.selectbox(
                "核心健康/体型需求",
                ["减脂", "塑型", "养生", "增重", "维持当前状态"]
            )
        with col_g2:
            dining_mode = st.radio(
                "今日就餐模式",
                ["点外卖", "自己做饭"],
                horizontal=True
            )
        with col_g3:
            body_status = st.selectbox(
                "当前特殊身体状态",
                ["常规状态", "生理期 / 肠胃敏感", "运动后恢复", "熬夜加班 / 需补能"]
            )

    # === 分组三：位置、预算 & 忌口条件 ===
    real_coords = None
    location_display_name = ""

    with st.container(border=True):
        if dining_mode == "点外卖":
            st.subheader("3️⃣ 定位、外卖预算 & 忌口设置")
            loc_options = ["📡 获取手机/浏览器实时真实定位 (GPS)"] + list(LOCATION_OFFSETS.keys())
            col_l1, col_l2 = st.columns([2, 1])
            with col_l1:
                location_choice = st.selectbox(
                    "当前所在定位（默认自动获取真实GPS，也支持切换）",
                    options=loc_options,
                    index=0
                )
            with col_l2:
                if location_choice == "📡 获取手机/浏览器实时真实定位 (GPS)":
                    geo_res = get_geolocation(component_key="real_gps_tracker") if HAS_JS_GEO else None
                    if geo_res and isinstance(geo_res, dict) and "coords" in geo_res:
                        lat = float(geo_res["coords"]["latitude"])
                        lon = float(geo_res["coords"]["longitude"])
                        acc = int(geo_res["coords"].get("accuracy", 30))
                        real_coords = (lat, lon)
                        location_display_name = reverse_geocode_coords(lat, lon)
                        st.metric("真实 GPS 已获取", f"精度 ±{acc}m", delta=f"{lat:.4f}°N, {lon:.4f}°E", delta_color="off")
                    else:
                        location_display_name = "真实GPS待授权（默认按校东门测算）"
                        st.metric("GPS 定位状态", "等待授权", delta="请在弹窗点允许", delta_color="off")
                else:
                    location_display_name = location_choice
                    st.metric("模拟定位状态", "已锁定", delta=LOCATION_OFFSETS[location_choice]["coords"], delta_color="off")

            if location_choice == "📡 获取手机/浏览器实时真实定位 (GPS)":
                if real_coords:
                    st.success(f"📍 当前真实位置识别：**{location_display_name}**")
                else:
                    st.info("💡 请在手机或浏览器顶部弹窗中点击【允许】获取真实位置；若部分App内嵌浏览器拦截定位，可切换上方备用定位或用手机默认浏览器打开。")

            col_p1, col_p2 = st.columns(2)
            with col_p1:
                max_budget = st.number_input("单餐外卖预算上限 (元)", value=30.0, step=1.0, format="%.1f")
            with col_p2:
                max_time = st.slider("可接受最长配送时间 (分钟)", min_value=15, max_value=60, value=35, step=5)
        else:
            st.subheader("3️⃣ 食材预算、烹饪耗时 & 忌口设置")
            location_choice = "居家 / 宿舍自炊场景"
            location_display_name = "居家 / 宿舍自炊场景"
            col_p1, col_p2 = st.columns(2)
            with col_p1:
                max_budget = st.number_input("单餐食材预算上限 (元)", value=25.0, step=1.0, format="%.1f")
            with col_p2:
                max_time = st.slider("可接受最长烹饪时间 (分钟)", min_value=10, max_value=60, value=30, step=5)

        col_p3, col_p4 = st.columns(2)
        with col_p3:
            taste_prefs = st.multiselect(
                "偏好品类（可多选，不选则智能全匹配）",
                ["轻食减脂", "暖胃汤粥", "中式快餐", "日韩西式", "面食粉类", "健康饮品"],
                default=[]
            )
        with col_p4:
            restrictions = st.multiselect(
                "个人忌口与过滤条件",
                ["忌辛辣", "忌海鲜鱼虾", "避免生冷"],
                default=[]
            )

    submit_clicked = st.button("✨ 生成代谢分析与智能推荐方案", type="primary", use_container_width=True)

    # === 异常输入校验拦截 ===
    validation_errors = validate_user_inputs(age, height_cm, weight_kg, max_budget, is_custom_occ, custom_occ_text)
    if validation_errors:
        for err in validation_errors:
            st.error(f"⚠️ 输入异常校验提示：{err}")
        st.stop()

    # === 计算 BMR & TDEE 并可视化展示 ===
    bmr, tdee, target_cal, macro_df = calculate_metabolism_and_macros(
        gender, age, height_cm, weight_kg, occupation, exercise_habit, diet_goal
    )

    st.divider()
    st.subheader("📊 个人代谢测算与每日热量分配")

    m1, m2, m3 = st.columns(3)
    m1.metric("BMR 基础代谢率", f"{bmr} kcal/天", help="静息状态下维持生命基本活动所需最低热量")
    m2.metric("TDEE 每日总消耗", f"{tdee} kcal/天", help="结合职业与运动习惯估算的每日总热量消耗")
    delta_cal = target_cal - tdee
    m3.metric(
        f"建议目标摄入（{diet_goal}）",
        f"{target_cal} kcal/天",
        delta=f"{delta_cal:+d} kcal vs TDEE" if delta_cal != 0 else "热量收支平衡",
        delta_color="normal" if delta_cal >= 0 else "inverse"
    )

    st.caption("📈 每日三大营养素热量分配柱状图（单位：kcal）")
    bar_chart = (
        alt.Chart(macro_df)
        .mark_bar(cornerRadiusTopLeft=8, cornerRadiusTopRight=8, size=56)
        .encode(
            x=alt.X("营养素:N", sort=["碳水化合物", "蛋白质", "脂肪"], axis=alt.Axis(labelAngle=0, title=None)),
            y=alt.Y("热量(kcal):Q", title="热量 (kcal)"),
            color=alt.Color(
                "营养素:N",
                scale=alt.Scale(
                    domain=["碳水化合物", "蛋白质", "脂肪"],
                    range=["#607052", "#B99471", "#A9B488"]
                ),
                legend=None
            ),
            tooltip=["营养素", "热量(kcal)", "克数(g)", "占比"]
        )
        .properties(height=230)
    )
    text_labels = bar_chart.mark_text(dy=-8, fontSize=12, fontWeight="bold", color="#2C3327").encode(
        text=alt.Text("热量(kcal):Q", format=".0f")
    )
    st.altair_chart(bar_chart + text_labels, use_container_width=True)

    st.dataframe(macro_df, use_container_width=True, hide_index=True)

    # === 检索过滤与 AI 建议生成 ===
    candidates = filter_and_score_items(
        dining_mode, location_choice, real_coords, taste_prefs, restrictions,
        max_budget, max_time, body_status, diet_goal, target_cal, st.session_state.excluded_ids
    )

    profile_ctx = {
        "gender": gender,
        "age": age,
        "height_cm": height_cm,
        "weight_kg": weight_kg,
        "occupation": occupation,
        "exercise_habit": exercise_habit,
        "diet_goal": diet_goal,
        "dining_mode": dining_mode,
        "location": location_display_name,
        "body_status": body_status,
        "bmr": bmr,
        "tdee": tdee,
        "target_cal": target_cal
    }

    if candidates.empty:
        st.warning("当前筛选条件下暂无完全匹配的餐品，建议适当放宽【预算上限】或【时间限制】，或点击侧边栏重置排斥列表。")
    else:
        overall_advice, rec_df, engine_label = generate_ai_plan_and_reasons(
            candidates, profile_ctx, macro_df, api_key, base_url, model_name
        )

        if submit_clicked:
            rec_names = "、".join(rec_df["title"].tolist())
            save_user_and_history(
                st.session_state.user_id, gender, age, height_cm, weight_kg,
                occupation, exercise_habit, diet_goal, dining_mode, location_display_name,
                bmr, tdee, target_cal, rec_names, overall_advice
            )
            st.toast("测算结果与推荐方案已自动存入【历史测算记录】！", icon="✅")

        st.markdown(f"""
        <div class="advice-banner">
            <b>🤖 AI 专属营养与行动建议（{engine_label}）：</b><br/>
            {overall_advice}
        </div>
        """, unsafe_allow_html=True)

        mode_heading = "🛵 附近高匹配外卖推荐" if dining_mode == "点外卖" else "🍳 定制健康自炊食谱推荐"
        st.subheader(mode_heading)
        st.caption(f"当前检索基准：{location_display_name} ｜ 共找到 {len(candidates)} 条符合条件结果，精选 Top {len(rec_df)}")

        fav_df = get_user_favorites(st.session_state.user_id)
        fav_ids = set(fav_df["item_id"].tolist()) if not fav_df.empty else set()

        for _, row in rec_df.iterrows():
            item_id = int(row["item_id"])
            tags_html = "".join([f"<span class='tag-pill'>{t}</span>" for t in row["tags"].split(",")])
            tags_html += f"<span class='tag-pill'>🔥 {row['calories']} kcal</span>"
            tags_html += f"<span class='tag-pill'>🥩 蛋白 {row['protein_g']}g · 碳水 {row['carbs_g']}g · 脂肪 {row['fat_g']}g</span>"

            if dining_mode == "点外卖":
                sub_meta = f"🏪 <b>{row['source_name']}</b>（{row['category']}） · ⭐ {row['rating']}分 · 📍 {row['distance_km']}km · ⏱️ 配送约{row['est_time_min']}分钟 · <b>¥{row['price']}</b>"
                action_label = "🛵 跳转下单"
            else:
                sub_meta = f"📖 <b>{row['source_name']}</b>（{row['category']}） · ⭐ {row['rating']}分 · ⏱️ 烹饪约{row['est_time_min']}分钟 · 🥬 食材预估 <b>¥{row['price']}</b>"
                action_label = "👩‍🍳 查看食材与做法"

            st.markdown(f"""
            <div class="dish-card">
                <div class="dish-header">
                    <span class="dish-title">{row['title']}</span>
                    <span class="match-badge">匹配度 {row['dss_score']}%</span>
                </div>
                <div class="merchant-sub">{sub_meta}</div>
                <div>{tags_html}</div>
                <div class="ai-reason-box">💡 <b>AI 推荐解读：</b>{row['ai_reason']}</div>
            </div>
            """, unsafe_allow_html=True)

            b1, b2, b3 = st.columns(3)
            with b1:
                is_fav = item_id in fav_ids
                btn_label = "💔 取消收藏" if is_fav else "❤️ 收藏方案"
                if st.button(btn_label, key=f"fav_{item_id}", use_container_width=True):
                    added = toggle_favorite(st.session_state.user_id, item_id)
                    st.toast("已加入我的收藏夹！" if added else "已取消收藏", icon="❤️" if added else "ℹ️")
                    st.rerun()
            with b2:
                if st.button("🚫 不感兴趣 / 换一个", key=f"ban_{item_id}", use_container_width=True):
                    st.session_state.excluded_ids.append(item_id)
                    st.toast(f"已排除【{row['title']}】，正在重新匹配...", icon="🔄")
                    st.rerun()
            with b3:
                with st.popover(action_label, use_container_width=True):
                    st.write(f"**名称**：{row['title']}")
                    st.write(f"**营养构成**：热量 {row['calories']} kcal ｜ 碳水 {row['carbs_g']}g ｜ 蛋白 {row['protein_g']}g ｜ 脂肪 {row['fat_g']}g")
                    st.info(row["detail_guide"])

# ------------------------------------------------------------------------------
# Tab 2: 我的收藏夹
# ------------------------------------------------------------------------------
with tab_fav:
    st.subheader("❤️ 我的收藏夹（SQLite 实时持久化）")
    st.caption("支持同时收藏【周边外卖菜品】与【居家健康食谱】，数据实时写入本地数据库 `favorites` 表。")
    fav_records = get_user_favorites(st.session_state.user_id)
    if fav_records.empty:
        st.info("暂无收藏记录，快去【智能评估与推荐】页面点击收藏吧！")
    else:
        for _, frow in fav_records.iterrows():
            with st.container(border=True):
                fc1, fc2 = st.columns([4, 1])
                with fc1:
                    badge = "🛵 外卖" if frow["mode"] == "点外卖" else "🍳 食谱"
                    st.markdown(f"**[{badge}] {frow['title']}** —— {frow['source_name']}")
                    st.caption(f"预估花费：¥{frow['price']} ｜ 热量：{frow['calories']} kcal（蛋白{frow['protein_g']}g） ｜ 收藏时间：{frow['fav_time']}")
                    st.write(f"📌 {frow['detail_guide']}")
                with fc2:
                    if st.button("移除", key=f"del_fav_{frow['item_id']}", use_container_width=True):
                        toggle_favorite(st.session_state.user_id, int(frow["item_id"]))
                        st.rerun()

# ------------------------------------------------------------------------------
# Tab 3: 历史测算与推荐记录
# ------------------------------------------------------------------------------
with tab_hist:
    st.subheader("🕒 历史测算与推荐记录")
    st.caption("每次点击【生成代谢分析与智能推荐方案】都会自动沉淀一条历史档案，方便回溯体重目标与饮食方案变化。")
    hist_df = get_user_history(st.session_state.user_id)

    if hist_df.empty:
        st.info("暂无历史测算记录，在首页点击【生成代谢分析与智能推荐方案】后即可自动记录！")
    else:
        if st.button("🗑️ 清空历史测算记录"):
            with get_conn() as conn:
                conn.execute("DELETE FROM history_logs WHERE user_id = ?", (st.session_state.user_id,))
                conn.commit()
            st.rerun()

        for _, hrow in hist_df.iterrows():
            with st.container(border=True):
                st.markdown(f"**🕒 {hrow['created_at']}** ｜ 模式：**{hrow['dining_mode']}** ｜ 目标：**{hrow['diet_goal']}** ｜ 定位：{hrow['scene_info']}")
                st.caption(f"代谢数据：BMR {int(hrow['bmr'])} kcal · TDEE {int(hrow['tdee'])} kcal · 建议摄入 {int(hrow['target_calories'])} kcal")
                st.write(f"**推荐方案**：{hrow['recommended_titles']}")
                st.info(f"AI 建议回顾：{hrow['ai_advice']}")

# ------------------------------------------------------------------------------
# Tab 4: MIS 系统架构与数据库实时看板
# ------------------------------------------------------------------------------
with tab_arch:
    st.subheader("📊 MIS 核心逻辑与数据库实时状态")
    st.markdown("""
    本原型严格遵循 **IPO（输入-处理-输出）模型** 与 **DSS（决策支持系统）多属性效用加权算法**：
    - **输入层 (Input)**：基础身体指标（性别/年龄/身高/体重/职业自定义/运动）、健康目标（减脂/塑型/养生/增重/维持当前状态）、就餐模式（点外卖/自己做饭）、真实GPS定位与预算忌口，前置异常处理校验。
    - **处理层 (Process)**：HTML5 地理定位与逆地理编码 → Mifflin-St Jeor 代谢公式计算 BMR/TDEE → 三大营养素动态比例拆解 → 硬性约束过滤 → 多维效用加权评分 → AI 语义推理建议。
    - **输出层 (Output)**：宏量营养素分布柱状图、AI 营养建议卡片、周边外卖/自炊食谱双模式推荐、收藏与历史档案闭环。
    """)

    with get_conn() as conn:
        u_df = pd.read_sql_query("SELECT * FROM users", conn)
        m_df = pd.read_sql_query("SELECT item_id, mode, source_name, category, title, price, calories, protein_g FROM food_items", conn)
        f_df = pd.read_sql_query("SELECT * FROM favorites", conn)
        h_df = pd.read_sql_query("SELECT log_id, created_at, dining_mode, diet_goal, scene_info, target_calories, recommended_titles FROM history_logs", conn)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("用户档案表 (users)", f"{len(u_df)} 条")
    c2.metric("外卖与食谱库 (food_items)", f"{len(m_df)} 条")
    c3.metric("收藏记录表 (favorites)", f"{len(f_df)} 条")
    c4.metric("历史测算表 (history_logs)", f"{len(h_df)} 条")

    with st.expander("🔍 查看用户档案表 (users)"):
        st.dataframe(u_df, use_container_width=True)
    with st.expander("🔍 查看外卖与食谱资源库 (food_items)"):
        st.dataframe(m_df, use_container_width=True)
    with st.expander("🔍 查看历史测算记录表 (history_logs)"):
        st.dataframe(h_df, use_container_width=True)
