\
    import os
    import telebot
    from telebot import types
    from collections import defaultdict
    import psycopg2
    import psycopg2.extras

    TOKEN = os.getenv("BOT_TOKEN")
    DATABASE_URL = os.getenv("DATABASE_URL")
    OWNER_ID = int(os.getenv("OWNER_ID", "123456789"))
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN env required")
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL env required for persistence")

    bot = telebot.TeleBot(TOKEN)

    # ---------------- DB helpers ----------------
    def get_conn():
        return psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.DictCursor)

    def init_db():
        queries = [
            """CREATE TABLE IF NOT EXISTS chats (chat_id BIGINT PRIMARY KEY, title TEXT, messages_count BIGINT DEFAULT 0)""",
            """CREATE TABLE IF NOT EXISTS admin_levels (chat_id BIGINT, user_id BIGINT, level INT, PRIMARY KEY (chat_id,user_id))""",
            """CREATE TABLE IF NOT EXISTS prefixes (chat_id BIGINT, user_id BIGINT, prefix TEXT, PRIMARY KEY (chat_id,user_id))""",
            """CREATE TABLE IF NOT EXISTS banned (chat_id BIGINT, user_id BIGINT, PRIMARY KEY (chat_id,user_id))""",
            """CREATE TABLE IF NOT EXISTS muted (chat_id BIGINT, user_id BIGINT, PRIMARY KEY (chat_id,user_id))""",
            """CREATE TABLE IF NOT EXISTS warns (chat_id BIGINT, user_id BIGINT, count INT DEFAULT 0, PRIMARY KEY (chat_id,user_id))""",
            """CREATE TABLE IF NOT EXISTS logs (id SERIAL PRIMARY KEY, ts TIMESTAMP DEFAULT now(), actor_id BIGINT, action TEXT, target_id BIGINT, chat_id BIGINT, details TEXT)"""
        ]
        conn = get_conn(); cur = conn.cursor()
        for q in queries:
            cur.execute(q)
        conn.commit(); cur.close(); conn.close()

    init_db()

    # ---------------- in-memory caches ----------------
    admin_levels = defaultdict(dict)
    prefixes = defaultdict(dict)
    banned = defaultdict(set)
    muted = defaultdict(set)
    warns = defaultdict(lambda: defaultdict(int))
    chats_list = set()
    messages_count = defaultdict(int)

    def load_all():
        conn = get_conn(); cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        cur.execute("SELECT chat_id, title, messages_count FROM chats")
        for r in cur.fetchall():
            cid = r['chat_id']; chats_list.add(cid); messages_count[cid] = int(r['messages_count'] or 0)
        cur.execute("SELECT chat_id, user_id, level FROM admin_levels")
        for r in cur.fetchall():
            admin_levels[r['chat_id']][r['user_id']] = r['level']
        cur.execute("SELECT chat_id, user_id, prefix FROM prefixes")
        for r in cur.fetchall():
            prefixes[r['chat_id']][r['user_id']] = r['prefix']
        cur.execute("SELECT chat_id, user_id FROM banned")
        for r in cur.fetchall():
            banned[r['chat_id']].add(r['user_id'])
        cur.execute("SELECT chat_id, user_id FROM muted")
        for r in cur.fetchall():
            muted[r['chat_id']].add(r['user_id'])
        cur.execute("SELECT chat_id, user_id, count FROM warns")
        for r in cur.fetchall():
            warns[r['chat_id']][r['user_id']] = int(r['count'] or 0)
        cur.close(); conn.close()

    load_all()

    # ---------------- persistence helpers ----------------
    def upsert_chat(cid, title=None):
        conn = get_conn(); cur = conn.cursor()
        cur.execute("INSERT INTO chats (chat_id, title, messages_count) VALUES (%s,%s,%s) ON CONFLICT (chat_id) DO UPDATE SET title = EXCLUDED.title", (cid, title, messages_count.get(cid,0)))
        conn.commit(); cur.close(); conn.close()

    def inc_message(cid):
        messages_count[cid] = messages_count.get(cid,0) + 1
        conn = get_conn(); cur = conn.cursor()
        cur.execute("INSERT INTO chats (chat_id, title, messages_count) VALUES (%s,%s,%s) ON CONFLICT (chat_id) DO UPDATE SET messages_count = chats.messages_count + 1", (cid, None, 1))
        conn.commit(); cur.close(); conn.close()

    def set_admin_db(cid, uid, level):
        admin_levels[cid][uid] = level
        conn = get_conn(); cur = conn.cursor()
        cur.execute("INSERT INTO admin_levels (chat_id,user_id,level) VALUES (%s,%s,%s) ON CONFLICT (chat_id,user_id) DO UPDATE SET level = EXCLUDED.level", (cid, uid, level))
        conn.commit(); cur.close(); conn.close()

    def remove_admin_db(cid, uid):
        admin_levels[cid].pop(uid, None)
        conn = get_conn(); cur = conn.cursor()
        cur.execute("DELETE FROM admin_levels WHERE chat_id=%s AND user_id=%s", (cid, uid))
        conn.commit(); cur.close(); conn.close()

    def set_prefix_db(cid, uid, prefix):
        prefixes[cid][uid] = prefix
        conn = get_conn(); cur = conn.cursor()
        cur.execute("INSERT INTO prefixes (chat_id,user_id,prefix) VALUES (%s,%s,%s) ON CONFLICT (chat_id,user_id) DO UPDATE SET prefix = EXCLUDED.prefix", (cid, uid, prefix))
        conn.commit(); cur.close(); conn.close()

    def remove_prefix_db(cid, uid):
        prefixes[cid].pop(uid, None)
        conn = get_conn(); cur = conn.cursor(); cur.execute("DELETE FROM prefixes WHERE chat_id=%s AND user_id=%s", (cid, uid)); conn.commit(); cur.close(); conn.close()

    def ban_db(cid, uid):
        banned[cid].add(uid); conn = get_conn(); cur = conn.cursor(); cur.execute("INSERT INTO banned (chat_id,user_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (cid, uid)); conn.commit(); cur.close(); conn.close()

    def unban_db(cid, uid):
        banned[cid].discard(uid); conn = get_conn(); cur = conn.cursor(); cur.execute("DELETE FROM banned WHERE chat_id=%s AND user_id=%s", (cid, uid)); conn.commit(); cur.close(); conn.close()

    def mute_db(cid, uid):
        muted[cid].add(uid); conn = get_conn(); cur = conn.cursor(); cur.execute("INSERT INTO muted (chat_id,user_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (cid, uid)); conn.commit(); cur.close(); conn.close()

    def unmute_db(cid, uid):
        muted[cid].discard(uid); conn = get_conn(); cur = conn.cursor(); cur.execute("DELETE FROM muted WHERE chat_id=%s AND user_id=%s", (cid, uid)); conn.commit(); cur.close(); conn.close()

    def warn_db(cid, uid):
        warns[cid][uid] = warns[cid].get(uid,0) + 1
        conn = get_conn(); cur = conn.cursor(); cur.execute("INSERT INTO warns (chat_id,user_id,count) VALUES (%s,%s,1) ON CONFLICT (chat_id,user_id) DO UPDATE SET count = warns.count + 1", (cid, uid)); conn.commit(); cur.close(); conn.close()

    def log_db(actor, action, target, cid, details=''):
        conn = get_conn(); cur = conn.cursor(); cur.execute("INSERT INTO logs (actor_id, action, target_id, chat_id, details) VALUES (%s,%s,%s,%s,%s)", (actor, action, target, cid, details)); conn.commit(); cur.close(); conn.close()

    # ---------------- permissions ----------------
    permissions = {
        'add_admin': 5,
        'remove_admin': 5,
        'ban': 2,
        'unban': 2,
        'mute': 2,
        'unmute': 2,
        'warn': 1,
        'setperm': 5,
        'admins': 1,
        'setprefix': 1,
        'removeprefix': 1,
        'changeprefix': 1,
        'prefixes': 1,
        'chats': 5
    }

    def get_level(cid, uid):
        if uid == OWNER_ID:
            return 5
        return admin_levels.get(cid, {}).get(uid, 0)

    def check_perm(cid, uid, cmd):
        return get_level(cid, uid) >= permissions.get(cmd, 0)

    def user_display(uid):
        try:
            u = bot.get_chat(uid)
            if getattr(u, 'username', None):
                return f\"@{u.username}\"
            if getattr(u, 'first_name', None):
                return u.first_name
        except Exception:
            pass
        return str(uid)

    # ---------------- message handler ----------------
    @bot.message_handler(func=lambda m: True, content_types=['text','photo','video','sticker','animation','voice','document'])
    def any_message(msg):
        cid = msg.chat.id
        chats_list.add(cid)
        inc_message(cid)
        try:
            title = getattr(msg.chat, 'title', None) or getattr(msg.chat, 'first_name', None)
            upsert_chat(cid, title)
        except Exception:
            pass
        if msg.chat.type in ('group','supergroup'):
            if msg.from_user.id in banned[cid] or msg.from_user.id in muted[cid]:
                try:
                    bot.delete_message(cid, msg.message_id)
                except Exception:
                    pass

    # ---------------- owner /chats ----------------
    @bot.message_handler(commands=['chats'])
    def cmd_chats(msg):
        if msg.chat.type != 'private' or msg.from_user.id != OWNER_ID:
            return
        if not chats_list:
            return bot.reply_to(msg, \"Бот пока ни в одном чате не состоит.\")
        kb = types.InlineKeyboardMarkup(row_width=1)
        for cid in sorted(chats_list):
            try:
                chat = bot.get_chat(cid)
                title = chat.title if getattr(chat,'title',None) else (chat.first_name or str(cid))
            except Exception:
                title = str(cid)
            kb.add(types.InlineKeyboardButton(text=f\"{title} (ID: {cid})\", callback_data=f\"chatinfo_{cid}\"))
        bot.reply_to(msg, \"Выберите чат:\", reply_markup=kb)

    @bot.callback_query_handler(func=lambda call: str(call.data).startswith('chatinfo_'))
    def callback_chatinfo(call):
        if call.from_user.id != OWNER_ID:
            return bot.answer_callback_query(call.id, \"Нет прав\")
        cid = int(call.data.split('_',1)[1])
        try:
            chat = bot.get_chat(cid)
            title = chat.title if getattr(chat,'title',None) else (chat.first_name or str(cid))
            members = 'unknown'
            try:
                members = bot.get_chat_member_count(cid)
            except Exception:
                members = 'unknown'
        except Exception as e:
            return bot.answer_callback_query(call.id, f\"Не могу получить инфо о чате: {e}\")
        admins_in_db = admin_levels.get(cid, {})
        admins_count = len(admins_in_db)
        msgs = messages_count.get(cid, 0)
        text = (f\"Информация о чате\\nНазвание: {title}\\nID: {cid}\\nУчастников (API): {members}\\nАдминов (в БД): {admins_count}\\nСообщений обработано: {msgs}\")
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(types.InlineKeyboardButton(text=\"Список админов\", callback_data=f\"listadmins_{cid}\"))
        kb.add(types.InlineKeyboardButton(text=\"Назначить админа\", callback_data=f\"owner_add_admin_{cid}\"))
        kb.add(types.InlineKeyboardButton(text=\"Снять админа\", callback_data=f\"owner_remove_admin_{cid}\"))
        bot.answer_callback_query(call.id)
        bot.send_message(call.from_user.id, text, reply_markup=kb)

    @bot.callback_query_handler(func=lambda call: str(call.data).startswith('listadmins_'))
    def callback_listadmins(call):
        if call.from_user.id != OWNER_ID:
            return bot.answer_callback_query(call.id, \"Нет прав\")
        cid = int(call.data.split('_',1)[1])
        admins_in_db = admin_levels.get(cid, {})
        if not admins_in_db:
            return bot.answer_callback_query(call.id, \"В этой базе нет админов для этого чата\")
        text = f\"Администраторы чата {cid}:\\n\"
        for uid,lvl in admins_in_db.items():
            text += f\"- {user_display(uid)} (уровень {lvl})\\n\"
        bot.answer_callback_query(call.id)
        bot.send_message(call.from_user.id, text)

    @bot.callback_query_handler(func=lambda call: str(call.data).startswith('owner_add_admin_'))
    def callback_owner_add(call):
        if call.from_user.id != OWNER_ID:
            return bot.answer_callback_query(call.id, \"Нет прав\")
        cid = int(call.data.split('_',2)[2])
        # ask owner to send: user_id level
        bot.answer_callback_query(call.id)
        bot.send_message(call.from_user.id, f\"Отправьте теперь в ответном сообщении: user_id level (пример: 123456789 3)\")
        # store a simple state in-memory via prefixes dict for owner (lightweight)
        prefixes['__owner_action__'] = {'action':'add_admin','chat_id':cid}

    @bot.callback_query_handler(func=lambda call: str(call.data).startswith('owner_remove_admin_'))
    def callback_owner_remove(call):
        if call.from_user.id != OWNER_ID:
            return bot.answer_callback_query(call.id, \"Нет прав\")
        cid = int(call.data.split('_',2)[2])
        bot.answer_callback_query(call.id)
        bot.send_message(call.from_user.id, f\"Отправьте теперь в ответном сообщении: user_id (пример: 123456789)\")
        prefixes['__owner_action__'] = {'action':'remove_admin','chat_id':cid}

    # owner reply handler for the stored action
    @bot.message_handler(func=lambda m: m.chat.type=='private' and m.from_user.id==OWNER_ID and '__owner_action__' in prefixes)
    def owner_action_handler(msg):
        action = prefixes.pop('__owner_action__', None)
        if not action:
            return
        act = action.get('action'); cid = action.get('chat_id')
        parts = msg.text.strip().split()
        if act == 'add_admin':
            if len(parts) != 2:
                return bot.reply_to(msg, \"Неверный формат. Отправьте: user_id level\")
            try:
                uid = int(parts[0]); level = int(parts[1])
            except:
                return bot.reply_to(msg, \"Неверный формат. Ожидаются числа.\")
            if level<1 or level>5:
                return bot.reply_to(msg, \"Уровень 1-5\")
            set_admin_db(cid, uid, level)
            log_db(msg.from_user.id, 'owner_add_admin', uid, cid, f'level={level}')
            return bot.reply_to(msg, f\"Назначено: {user_display(uid)} уровень {level} в чате {cid}\")
        if act == 'remove_admin':
            if len(parts) != 1:
                return bot.reply_to(msg, \"Неверный формат. Отправьте: user_id\")
            try:
                uid = int(parts[0])
            except:
                return bot.reply_to(msg, \"Неверный формат. Ожидается число.\")
            remove_admin_db(cid, uid)
            log_db(msg.from_user.id, 'owner_remove_admin', uid, cid, '')
            return bot.reply_to(msg, f\"Снят админ: {user_display(uid)} в чате {cid}\")

    # ---------------- group commands (per-chat) ----------------
    @bot.message_handler(commands=['add_admin'])
    def cmd_add_admin(msg):
        if msg.chat.type not in ('group','supergroup'):
            return bot.reply_to(msg, \"Только в чате (ответом на сообщение)\")
        if not msg.reply_to_message:
            return bot.reply_to(msg, \"Ответьте на сообщение пользователя\")
        parts = msg.text.split()
        if len(parts)<2:
            return bot.reply_to(msg, \"Укажите уровень: /add_admin <1-5>\")
        try:
            level = int(parts[1])
        except:
            return bot.reply_to(msg, \"Неверный уровень\")
        if level<1 or level>5:
            return bot.reply_to(msg, \"Уровень 1-5\")
        uid = msg.reply_to_message.from_user.id
        # check permission
        if get_level(msg.chat.id, msg.from_user.id) < 5:
            return bot.reply_to(msg, \"Нет прав\") 
        set_admin_db(msg.chat.id, uid, level)
        log_db(msg.from_user.id, 'add_admin', uid, msg.chat.id, f'level={level}')
        bot.reply_to(msg, f\"{user_display(uid)} назначен админом уровня {level}\")

    @bot.message_handler(commands=['remove_admin'])
    def cmd_remove_admin(msg):
        if msg.chat.type not in ('group','supergroup'): return bot.reply_to(msg, \"Только в чате\")
        if not msg.reply_to_message: return bot.reply_to(msg, \"Ответьте на сообщение пользователя\")
        if get_level(msg.chat.id, msg.from_user.id) < 5: return bot.reply_to(msg, \"Нет прав\")
        uid = msg.reply_to_message.from_user.id
        remove_admin_db(msg.chat.id, uid)
        log_db(msg.from_user.id, 'remove_admin', uid, msg.chat.id, '')
        bot.reply_to(msg, f\"{user_display(uid)} снят с админов\")\n\n    # moderation commands (ban/mute/unban/unmute/warn)\n    @bot.message_handler(commands=['ban'])\n    def cmd_ban(msg):\n        if msg.chat.type not in ('group','supergroup'):\n            return bot.reply_to(msg, \"Только в чате\")\n        if not msg.reply_to_message:\n            return bot.reply_to(msg, \"Ответьте на сообщение пользователя\")\n        actor_level = get_level(msg.chat.id, msg.from_user.id)\n        if actor_level < permissions['ban']:\n            return bot.reply_to(msg, \"Нет прав\")\n        target = msg.reply_to_message.from_user.id\n        if get_level(msg.chat.id, target) >= actor_level:\n            return bot.reply_to(msg, \"Нельзя банить равного/старшего администратора\")\n        ban_db(msg.chat.id, target)\n        try:\n            bot.kick_chat_member(msg.chat.id, target)\n        except Exception:\n            pass\n        log_db(msg.from_user.id, 'ban', target, msg.chat.id, '')\n        bot.reply_to(msg, f\"{user_display(target)} забанен\")\n\n    @bot.message_handler(commands=['unban'])\n    def cmd_unban(msg):\n        if msg.chat.type not in ('group','supergroup'):\n            return bot.reply_to(msg, \"Только в чате\")\n        actor_level = get_level(msg.chat.id, msg.from_user.id)\n        if actor_level < permissions['unban']:\n            return bot.reply_to(msg, \"Нет прав\")\n        if not msg.reply_to_message: return bot.reply_to(msg, \"Ответьте на сообщение пользователя\")\n        target = msg.reply_to_message.from_user.id\n        unban_db(msg.chat.id, target)\n        try:\n            bot.unban_chat_member(msg.chat.id, target)\n        except Exception:\n            pass\n        log_db(msg.from_user.id, 'unban', target, msg.chat.id, '')\n        bot.reply_to(msg, f\"{user_display(target)} разбанен\")\n\n    @bot.message_handler(commands=['mute'])\n    def cmd_mute(msg):\n        if msg.chat.type not in ('group','supergroup'):\n            return bot.reply_to(msg, \"Только в чате\")\n        actor_level = get_level(msg.chat.id, msg.from_user.id)\n        if actor_level < permissions['mute']:\n            return bot.reply_to(msg, \"Нет прав\")\n        if not msg.reply_to_message: return bot.reply_to(msg, \"Ответьте на сообщение пользователя\")\n        target = msg.reply_to_message.from_user.id\n        if get_level(msg.chat.id, target) >= actor_level:\n            return bot.reply_to(msg, \"Нельзя мьютить равного/старшего администратора\")\n        mute_db(msg.chat.id, target)\n        try:\n            bot.restrict_chat_member(msg.chat.id, target, permissions=types.ChatPermissions(can_send_messages=False))\n        except Exception:\n            pass\n        log_db(msg.from_user.id, 'mute', target, msg.chat.id, '')\n        bot.reply_to(msg, f\"{user_display(target)} замьючен\")\n\n    @bot.message_handler(commands=['unmute'])\n    def cmd_unmute(msg):\n        if msg.chat.type not in ('group','supergroup'):\n            return bot.reply_to(msg, \"Только в чате\")\n        actor_level = get_level(msg.chat.id, msg.from_user.id)\n        if actor_level < permissions['unmute']:\n            return bot.reply_to(msg, \"Нет прав\")\n        if not msg.reply_to_message: return bot.reply_to(msg, \"Ответьте на сообщение пользователя\")\n        target = msg.reply_to_message.from_user.id\n        unmute_db(msg.chat.id, target)\n        try:\n            bot.restrict_chat_member(msg.chat.id, target, permissions=types.ChatPermissions(\n                can_send_messages=True, can_send_media_messages=True, can_send_polls=True, can_send_other_messages=True,\n                can_add_web_page_previews=True, can_change_info=True, can_invite_users=True, can_pin_messages=True\n            ))\n        except Exception:\n            pass\n        log_db(msg.from_user.id, 'unmute', target, msg.chat.id, '')\n        bot.reply_to(msg, f\"{user_display(target)} размьючен\")\n\n    @bot.message_handler(commands=['warn'])\n    def cmd_warn(msg):\n        if msg.chat.type not in ('group','supergroup'):\n            return bot.reply_to(msg, \"Только в чате\")\n        actor_level = get_level(msg.chat.id, msg.from_user.id)\n        if actor_level < permissions['warn']:\n            return bot.reply_to(msg, \"Нет прав\")\n        if not msg.reply_to_message: return bot.reply_to(msg, \"Ответьте на сообщение пользователя\")\n        target = msg.reply_to_message.from_user.id\n        if get_level(msg.chat.id, target) >= actor_level:\n            return bot.reply_to(msg, \"Нельзя предупреждать равного/старшего администратора\")\n        warn_db(msg.chat.id, target)\n        log_db(msg.from_user.id, 'warn', target, msg.chat.id, '')\n        bot.reply_to(msg, f\"{user_display(target)} получил предупреждение ({warns[msg.chat.id][target]})\")\n\n    # ---------------- prefix commands ----------------\n    @bot.message_handler(commands=['setprefix'])\n    def cmd_setprefix(msg):\n        if msg.chat.type not in ('group','supergroup'): return bot.reply_to(msg, \"Только в чате\")\n        actor_level = get_level(msg.chat.id, msg.from_user.id)\n        if actor_level < permissions['setprefix']: return bot.reply_to(msg, \"Нет прав\")\n        if not msg.reply_to_message: return bot.reply_to(msg, \"Ответьте на сообщение пользователя\")\n        parts = msg.text.split(maxsplit=1)\n        if len(parts)<2: return bot.reply_to(msg, \"Использование: /setprefix <префикс>\")\n        pref = parts[1].strip()\n        uid = msg.reply_to_message.from_user.id\n        set_prefix_db(msg.chat.id, uid, pref)\n        log_db(msg.from_user.id, 'setprefix', uid, msg.chat.id, f'prefix={pref}')\n        bot.reply_to(msg, f\"Префикс {pref} установлен для {user_display(uid)}\")\n\n    @bot.message_handler(commands=['removeprefix'])\n    def cmd_removeprefix(msg):\n        if msg.chat.type not in ('group','supergroup'): return bot.reply_to(msg, \"Только в чате\")\n        if get_level(msg.chat.id, msg.from_user.id) < permissions['removeprefix']: return bot.reply_to(msg, \"Нет прав\")\n        if not msg.reply_to_message: return bot.reply_to(msg, \"Ответьте на сообщение пользователя\")\n        uid = msg.reply_to_message.from_user.id\n        remove_prefix_db(msg.chat.id, uid)\n        log_db(msg.from_user.id, 'removeprefix', uid, msg.chat.id, '')\n        bot.reply_to(msg, f\"Префикс удалён у {user_display(uid)}\")\n\n    @bot.message_handler(commands=['prefixes'])\n    def cmd_prefixes(msg):\n        if msg.chat.type not in ('group','supergroup'): return bot.reply_to(msg, \"Только в чате\")\n        if get_level(msg.chat.id, msg.from_user.id) < permissions['prefixes']: return bot.reply_to(msg, \"Нет прав\")\n        p = prefixes.get(msg.chat.id,{})\n        if not p: return bot.reply_to(msg, \"В этом чате нет префиксов\")\n        text = \"Префиксы в этом чате:\\n\"\n        for uid,pref in p.items(): text += f\"- {user_display(uid)}: {pref}\\n\"\n        bot.reply_to(msg, text)\n\n    # ---------------- startup ----------------\n    if __name__ == '__main__':\n        print('Bot started with persistence')\n        bot.infinity_polling()\n    