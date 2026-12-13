import sys
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

from app import create_app
from extensions import db
from models import User, Coupon, Redemption, Category, MerchantProfile
from utils import tw_now


def test_platform():
    app = create_app()
    client = app.test_client()

    print("🔍 [1/12] 測試首頁六大類型、僅顯示可使用優惠與真實代碼...")
    res = client.get('/')
    assert res.status_code == 200
    html = res.data.decode('utf-8')
    assert '鈔捷徑' in html
    for cat_label in ['速食專區', '飲料專區', '便利商店專區', '火鍋餐廳專區', '甜點冰品專區', '超市咖啡專區']:
        assert cat_label in html, f"缺少分類: {cat_label}"
    assert 'P0390' in html
    assert '50566' in html
    # 已過期/已領完歷史券不可出現在首頁可使用清單中
    for expired_code in ['MCD1111', 'SUMMERFRY', '50541', 'OLD2025']:
        assert expired_code not in html, f"過期券 {expired_code} 不應出現在首頁"
    print("   ✅ 六大類型與首頁只顯示可用優惠券驗證通過！")

    print("🔍 [2/12] 測試 RESTful API /api/v1/coupons 篩選、排序與可用性過濾...")
    cats_res = client.get('/api/v1/categories')
    assert cats_res.status_code == 200
    cats_json = cats_res.get_json()
    assert len(cats_json['categories']) == 6
    for c_item in cats_json['categories']:
        assert c_item['active_coupons_count'] > 0, f"分類 {c_item['name']} 應至少有一檔可用優惠"

    res = client.get('/api/v1/coupons?category=fastfood&sort=savings')
    assert res.status_code == 200
    json_data = res.get_json()
    assert json_data['success'] is True
    assert len(json_data['coupons']) > 0
    assert all(c['is_valid_now'] is True for c in json_data['coupons'])
    savings_list = [c['savings_amount'] for c in json_data['coupons']]
    assert savings_list == sorted(savings_list, reverse=True)
    print(f"   ✅ 6 大分類 API 與排序過濾通過（速食可用 {len(json_data['coupons'])} 檔）！")

    print("🔍 [3/12] 測試點擊店家查看過去 1 年歷史優惠券（含最長 1 年上限過濾）...")
    with app.app_context():
        mcd = MerchantProfile.query.filter_by(brand_name="麥當勞 McDonald's").first()
        mcd_id = mcd.id

    store_res = client.get(f'/store/{mcd_id}')
    assert store_res.status_code == 200
    store_html = store_res.data.decode('utf-8')
    assert 'MCD1111' in store_html
    assert 'SUMMERFRY' in store_html
    assert 'OLD2025' not in store_html, "超過 1 年之歷史優惠券不應顯示"

    store_api = client.get(f'/api/v1/stores/{mcd_id}/coupons')
    assert store_api.status_code == 200
    store_json = store_api.get_json()
    assert store_json['success'] is True
    codes_in_history = [c['promo_code'] for c in store_json['coupons']]
    assert 'MCD1111' in codes_in_history and 'SUMMERFRY' in codes_in_history
    assert 'OLD2025' not in codes_in_history
    print(f"   ✅ 店家近 1 年歷史專頁與 API 驗證通過（麥當勞近 1 年共 {store_json['count']} 檔）！")

    print("🔍 [4/12] 測試消費者登入與我的錢包...")
    login_res = client.post('/auth/login', data={
        'login_input': 'demo@dealhub.com',
        'password': 'user123'
    }, follow_redirects=True)
    assert login_res.status_code == 200

    wallet_res = client.get('/wallet')
    assert wallet_res.status_code == 200
    assert '我的省錢錢包' in wallet_res.data.decode('utf-8')
    print("   ✅ 消費者登入與錢包頁面渲染成功！")

    print("🔍 [5/12] 測試 RESTful 核銷、每人限額防呆及領滿後自動從可用清單隱藏...")
    now = tw_now()
    with app.app_context():
        user = User.query.filter_by(email='demo@dealhub.com').first()
        redeemed_ids = [r.coupon_id for r in Redemption.query.filter_by(user_id=user.id).all()]
        available_coupon = Coupon.query.filter(
            ~Coupon.id.in_(redeemed_ids),
            Coupon.is_active.is_(True),
            Coupon.start_date <= now,
            Coupon.end_date >= now,
            Coupon.redeemed_count < Coupon.total_quantity
        ).first()
        available_id = available_coupon.id
        title = available_coupon.title
        max_limit = available_coupon.max_per_user

    for idx in range(max_limit):
        redeem_res = client.post(f'/api/v1/coupons/{available_id}/redeem')
        assert redeem_res.status_code == 200
        redeem_json = redeem_res.get_json()
        assert redeem_json['success'] is True
        if idx == 0:
            print(f"   ✅ 「{title}」核銷成功！代碼: {redeem_json['redemption']['redemption_code']}")

    # 達個人限領上限後，應拒絕再度核銷且自動不顯示於該消費者之可使用清單
    retry_res = client.post(f'/api/v1/coupons/{available_id}/redeem')
    assert retry_res.status_code == 400
    after_list = client.get('/api/v1/coupons').get_json()['coupons']
    assert all(c['id'] != available_id for c in after_list), "已達個人上限之優惠券應自動從可使用列表隱藏"
    print(f"   ✅ 個人上限 ({max_limit} 次) 防呆與自動隱藏驗證通過！")

    print("🔍 [6/12] 測試商家登入與商業數據儀表板...")
    client.get('/auth/logout', follow_redirects=True)
    m_login = client.post('/auth/login', data={
        'login_input': 'mcd@dealhub.com',
        'password': 'mcd123'
    }, follow_redirects=True)
    assert m_login.status_code == 200

    dash_res = client.get('/merchant/dashboard')
    assert dash_res.status_code == 200
    assert '商業數據儀表板' in dash_res.data.decode('utf-8')
    analytics_api = client.get('/api/v1/merchant/analytics')
    assert analytics_api.status_code == 200
    a_json = analytics_api.get_json()
    print(f"   ✅ 麥當勞商家儀表板載入通過！總曝光: {a_json['metrics']['total_views']}, 轉換率: {a_json['metrics']['conversion_rate']}%")

    print("🔍 [7/12] 測試商家門市憑證驗票與防重複折抵...")
    with app.app_context():
        mcd_coupon = Coupon.query.join(Coupon.merchant).filter_by(brand_name="麥當勞 McDonald's").first()
        mcd_redemption = Redemption.query.filter_by(coupon_id=mcd_coupon.id).first()
        mcd_code = mcd_redemption.redemption_code

    v1 = client.post('/api/v1/merchant/verify-code', json={'code': mcd_code})
    assert v1.status_code == 200 and v1.get_json()['already_verified'] is False
    v2 = client.post('/api/v1/merchant/verify-code', json={'code': mcd_code})
    assert v2.status_code == 200 and v2.get_json()['already_verified'] is True
    print(f"   ✅ 門市驗票與重複驗票警示驗證通過！({mcd_code})")

    print("🔍 [8/12] 測試平台最高管理員總控台 (RBAC 防越權)...")
    client.get('/auth/logout', follow_redirects=True)
    client.post('/auth/login', data={'login_input': 'admin@dealhub.com', 'password': 'admin123'}, follow_redirects=True)
    admin_res = client.get('/admin/dashboard')
    assert admin_res.status_code == 200
    assert 'RBAC 最高權限核心' in admin_res.data.decode('utf-8')
    print("   ✅ 平台管理員 RBAC 總控台驗證通過！")

    print("🔍 [9/12] 測試未授權防護 (RBAC Security Guard)...")
    client.get('/auth/logout', follow_redirects=True)
    guard_res = client.get('/merchant/dashboard', follow_redirects=True)
    assert '請先登入帳號' in guard_res.data.decode('utf-8')
    print("   ✅ RBAC 權限攔截防護正常運作！")

    print("🔍 [10/12] 測試 SEO /robots.txt 與 /sitemap.xml...")
    robots_res = client.get('/robots.txt')
    assert robots_res.status_code == 200 and 'Sitemap:' in robots_res.data.decode('utf-8')
    sitemap_res = client.get('/sitemap.xml')
    assert sitemap_res.status_code == 200 and '/store/' in sitemap_res.data.decode('utf-8')
    print("   ✅ SEO 路由驗證通過！")

    print("🔍 [11/12] 測試即時網路情報依發布時間由新到舊排序...")
    deals_res = client.get('/api/v1/deals/live')
    assert deals_res.status_code == 200
    deals_json = deals_res.get_json()
    assert deals_json['success'] is True
    pub_times = [d['published_at'] for d in deals_json['deals'] if d.get('published_at')]
    assert pub_times == sorted(pub_times, reverse=True), f"即時情報未依時間排序: {pub_times}"
    print(f"   ✅ 即時情報時間排序驗證通過（共 {deals_json['count']} 則，由新到舊排序）！")

    print("🔍 [12/12] 測試商家專頁篩選 Tabs (?status=usable / ?status=past)...")
    usable_tab = client.get(f'/store/{mcd_id}?status=usable')
    past_tab = client.get(f'/store/{mcd_id}?status=past')
    assert usable_tab.status_code == 200 and past_tab.status_code == 200
    assert 'MCD1111' not in usable_tab.data.decode('utf-8')
    assert 'MCD1111' in past_tab.data.decode('utf-8')
    print("   ✅ 店家專頁篩選 Tabs 驗證通過！")

    print("\n🎉 平台所有 12 項核心功能與新需求測試全數通過！")


if __name__ == '__main__':
    test_platform()
