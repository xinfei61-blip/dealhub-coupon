from datetime import datetime, timedelta, timezone
from flask_login import current_user

TAIPEI_TZ = timezone(timedelta(hours=8))


def tw_now() -> datetime:
    """回傳台北時間 (UTC+8) 的 naive datetime，與前端 datetime-local 及資料庫保持一致。"""
    return datetime.now(TAIPEI_TZ).replace(tzinfo=None)


def query_usable_coupons(category_param: str = '', search_param: str = '', sort_by: str = 'newest'):
    """
    查詢「目前消費者真正可使用」的優惠券：
    1. 活動為上架啟用狀態 (is_active=True)
    2. 處於有效期間內 (start_date <= now <= end_date)
    3. 尚有剩餘數量 (redeemed_count < total_quantity)
    4. 若為已登入消費者，排除已達個人限領次數 (max_per_user) 之優惠券
    """
    from extensions import db
    from models import Coupon, Category, MerchantProfile, Redemption

    now = tw_now()
    query = Coupon.query.filter(
        Coupon.is_active.is_(True),
        Coupon.start_date <= now,
        Coupon.end_date >= now,
        Coupon.redeemed_count < Coupon.total_quantity
    )

    if current_user.is_authenticated and current_user.is_consumer:
        exhausted_ids = [
            row[0] for row in db.session.query(Redemption.coupon_id)
            .join(Coupon, Redemption.coupon_id == Coupon.id)
            .filter(Redemption.user_id == current_user.id, Redemption.status == 'completed')
            .group_by(Redemption.coupon_id, Coupon.max_per_user)
            .having(db.func.count(Redemption.id) >= Coupon.max_per_user)
            .all()
        ]
        if exhausted_ids:
            query = query.filter(~Coupon.id.in_(exhausted_ids))

    selected_category = None
    if category_param:
        selected_category = Category.query.filter(
            (Category.slug == category_param) | (Category.name == category_param)
        ).first()
        if selected_category:
            query = query.filter(Coupon.category_id == selected_category.id)

    if search_param:
        query = query.join(MerchantProfile).filter(
            (Coupon.title.ilike(f'%{search_param}%')) |
            (Coupon.description.ilike(f'%{search_param}%')) |
            (MerchantProfile.brand_name.ilike(f'%{search_param}%'))
        )

    if sort_by == 'savings':
        query = query.order_by(Coupon.savings_amount.desc(), Coupon.created_at.desc())
    elif sort_by == 'popular':
        query = query.order_by(Coupon.redeemed_count.desc(), Coupon.created_at.desc())
    else:
        query = query.order_by(Coupon.created_at.desc())

    return query.all(), selected_category


def get_store_year_history(merchant_id: int):
    """
    取得特定店家近 1 年內（365 天內）發放的所有優惠券（含目前可使用與過去已結束紀錄）。
    """
    from models import Coupon, MerchantProfile, Redemption

    merchant = MerchantProfile.query.get_or_404(merchant_id)
    now = tw_now()
    one_year_ago = now - timedelta(days=365)

    coupons = Coupon.query.filter(
        Coupon.merchant_id == merchant.id,
        Coupon.end_date >= one_year_ago
    ).order_by(Coupon.start_date.desc(), Coupon.created_at.desc()).all()

    user_counts = {}
    if current_user.is_authenticated and current_user.is_consumer:
        rows = Redemption.query.filter_by(user_id=current_user.id, status='completed').all()
        for r in rows:
            user_counts[r.coupon_id] = user_counts.get(r.coupon_id, 0) + 1

    records = []
    for c in coupons:
        used_by_user = user_counts.get(c.id, 0)
        if not c.is_active:
            status_code, status_label, badge_cls = 'inactive', '已下架', 'bg-secondary-subtle text-secondary'
        elif now < c.start_date:
            status_code, status_label, badge_cls = 'upcoming', '尚未開始', 'bg-info-subtle text-info-emphasis'
        elif now > c.end_date:
            status_code, status_label, badge_cls = 'expired', '已過期', 'bg-light text-muted border'
        elif c.remaining_quantity <= 0:
            status_code, status_label, badge_cls = 'exhausted', '已領完', 'bg-danger-subtle text-danger'
        elif current_user.is_authenticated and current_user.is_consumer and used_by_user >= c.max_per_user:
            status_code, status_label, badge_cls = 'user_limit', '您已領滿', 'bg-warning-subtle text-warning-emphasis'
        else:
            status_code, status_label, badge_cls = 'usable', '可使用', 'bg-success-subtle text-success'

        records.append({
            'coupon': c,
            'status_code': status_code,
            'status_label': status_label,
            'badge_cls': badge_cls,
            'used_by_user': used_by_user,
        })

    return merchant, records
