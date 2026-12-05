"""账号容量：RSS、AI 对话、云小说三者共享 10MB，特权账号不限。

统一口径（沿用 novels.py _quota_view 的三元组模式）：
- 已用字节 = 书库文件（novels.size 之和）
  + AI 对话（conversations 与 messages 的 TEXT 内容按 UTF-8 字节数）
  + RSS 订阅（rss_feeds 的 title/url 文本字节数）。
- 全部从现有表实时计算，无需回填；删除书/会话/订阅即释放容量。
- 特权用户（config.json privileged_users）上限为 None（不限）。
"""

QUOTA_BYTES = 10 * 1024 * 1024   # 普通用户账号总容量；特权用户无上限


def used_bytes(db, uid):
    """账号当前已用字节（三处合计，实时计算覆盖存量数据）。"""
    novel = db.execute(
        "SELECT COALESCE(SUM(size),0) AS s FROM novels WHERE owner_id=?",
        (uid,)).fetchone()["s"]
    ai = db.execute(
        "SELECT COALESCE(SUM(LENGTH(CAST(content AS BLOB))),0) AS s "
        "FROM messages WHERE conv_id IN "
        "(SELECT id FROM conversations WHERE user_id=?)", (uid,)).fetchone()["s"]
    conv = db.execute(
        "SELECT COALESCE(SUM(LENGTH(CAST(title AS BLOB))),0) AS s "
        "FROM conversations WHERE user_id=?", (uid,)).fetchone()["s"]
    rss = db.execute(
        "SELECT COALESCE(SUM(LENGTH(CAST(title AS BLOB)))"
        "+SUM(LENGTH(CAST(url AS BLOB))),0) AS s "
        "FROM rss_feeds WHERE user_id=?", (uid,)).fetchone()["s"]
    return novel + ai + conv + rss


def quota_view(user, db):
    """返回 (是否特权, 已用字节, 上限字节或None)，供页面展示与写入校验。"""
    from helpers import is_privileged
    privileged = is_privileged(user["username"])
    used = used_bytes(db, user["id"])
    return privileged, used, (None if privileged else QUOTA_BYTES)
