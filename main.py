import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    ConversationHandler,
    filters,
)
from telegram.constants import ParseMode
import sqlite3
from datetime import datetime, timedelta
import hashlib
import json
import asyncio

# Configuration
BOT_TOKEN = "8557980527:AAE7qDZSiriFqunIf6S8i5S8Ufs1X4tVta4"
BOT_USERNAME = "Confesswhatulikebot"
CHANNEL_ID = "-1003607990365"
ADMIN_IDS = [1376681483]

# Conversation states
AWAITING_CONFESSION = 1
AWAITING_REPLY_USERNAME = 2
AWAITING_REPLY_MESSAGE = 3
IN_PRIVATE_CHAT = 4

# Database setup
def init_db():
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    
    # Drop existing tables if they have the wrong schema
    c.execute("DROP TABLE IF EXISTS confessions")
    c.execute("DROP TABLE IF EXISTS banned_users")
    c.execute("DROP TABLE IF EXISTS rate_limits")
    c.execute("DROP TABLE IF EXISTS stats")
    c.execute("DROP TABLE IF EXISTS reactions")
    c.execute("DROP TABLE IF EXISTS replies")
    c.execute("DROP TABLE IF EXISTS private_chats")
    
    # Confessions table
    c.execute('''CREATE TABLE confessions
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_hash TEXT,
                  text TEXT,
                  media_type TEXT,
                  media_id TEXT,
                  status TEXT DEFAULT 'pending',
                  submission_time TIMESTAMP,
                  approval_time TIMESTAMP,
                  confession_number INTEGER,
                  category TEXT,
                  admin_id INTEGER,
                  channel_message_id INTEGER)''')
    
    # Banned users table
    c.execute('''CREATE TABLE banned_users
                 (user_hash TEXT PRIMARY KEY,
                  reason TEXT,
                  ban_time TIMESTAMP)''')
    
    # Rate limiting table
    c.execute('''CREATE TABLE rate_limits
                 (user_hash TEXT PRIMARY KEY,
                  last_submission TIMESTAMP,
                  submission_count INTEGER DEFAULT 0)''')
    
    # Statistics table
    c.execute('''CREATE TABLE stats
                 (key TEXT PRIMARY KEY,
                  value INTEGER DEFAULT 0)''')
    
    # Reactions table
    c.execute('''CREATE TABLE reactions
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  confession_number INTEGER,
                  user_hash TEXT,
                  reaction TEXT,
                  timestamp TIMESTAMP,
                  UNIQUE(confession_number, user_hash, reaction))''')
    
    # Replies table
    c.execute('''CREATE TABLE replies
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  confession_number INTEGER,
                  user_hash TEXT,
                  username TEXT,
                  reply_text TEXT,
                  status TEXT DEFAULT 'pending',
                  submission_time TIMESTAMP,
                  approval_time TIMESTAMP,
                  channel_message_id INTEGER)''')
    
    # Private chats table
    c.execute('''CREATE TABLE private_chats
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  confession_number INTEGER,
                  confessor_hash TEXT,
                  replier_hash TEXT,
                  reply_id INTEGER,
                  status TEXT DEFAULT 'active',
                  started_time TIMESTAMP,
                  last_message_time TIMESTAMP)''')
    
    conn.commit()
    conn.close()
    print("✅ Database initialized successfully!")

# Helper functions
def hash_user_id(user_id):
    """Hash user ID for privacy"""
    return hashlib.sha256(str(user_id).encode()).hexdigest()

def is_admin(user_id):
    """Check if user is an admin"""
    return user_id in ADMIN_IDS

def is_banned(user_id):
    """Check if user is banned"""
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    user_hash = hash_user_id(user_id)
    c.execute("SELECT * FROM banned_users WHERE user_hash = ?", (user_hash,))
    result = c.fetchone()
    conn.close()
    return result is not None

def check_rate_limit(user_id):
    """Check if user is rate limited (max 5 submissions per hour)"""
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    user_hash = hash_user_id(user_id)
    
    c.execute("SELECT last_submission, submission_count FROM rate_limits WHERE user_hash = ?", 
              (user_hash,))
    result = c.fetchone()
    
    if result:
        last_submission = datetime.fromisoformat(result[0])
        count = result[1]
        
        # Reset if more than 1 hour has passed
        if datetime.now() - last_submission > timedelta(hours=1):
            c.execute("UPDATE rate_limits SET submission_count = 1, last_submission = ? WHERE user_hash = ?",
                     (datetime.now().isoformat(), user_hash))
            conn.commit()
            conn.close()
            return True
        
        # Check if limit exceeded
        if count >= 5:
            conn.close()
            return False
        
        # Increment count
        c.execute("UPDATE rate_limits SET submission_count = submission_count + 1, last_submission = ? WHERE user_hash = ?",
                 (datetime.now().isoformat(), user_hash))
    else:
        c.execute("INSERT INTO rate_limits (user_hash, last_submission, submission_count) VALUES (?, ?, 1)",
                 (user_hash, datetime.now().isoformat()))
    
    conn.commit()
    conn.close()
    return True

def get_next_confession_number():
    """Get the next confession number"""
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    c.execute("SELECT MAX(confession_number) FROM confessions WHERE status = 'approved'")
    result = c.fetchone()[0]
    conn.close()
    return (result or 0) + 1

def update_stats(key, increment=1):
    """Update statistics"""
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    c.execute("INSERT INTO stats (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = value + ?",
             (key, increment, increment))
    conn.commit()
    conn.close()

def get_reaction_counts(confession_number):
    """Get reaction counts for a confession"""
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    c.execute("""SELECT reaction, COUNT(*) FROM reactions 
                 WHERE confession_number = ? 
                 GROUP BY reaction""", (confession_number,))
    results = c.fetchall()
    conn.close()
    return dict(results)

def get_reply_count(confession_number):
    """Get number of approved replies for a confession"""
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM replies WHERE confession_number = ? AND status = 'approved'", 
              (confession_number,))
    count = c.fetchone()[0]
    conn.close()
    return count

def create_interactive_buttons(confession_number):
    """Create interactive buttons for confession posts"""
    keyboard = [
        [
            InlineKeyboardButton("❤️", callback_data=f"react_{confession_number}_love"),
            InlineKeyboardButton("😂", callback_data=f"react_{confession_number}_funny"),
            InlineKeyboardButton("😮", callback_data=f"react_{confession_number}_wow"),
        ],
        [
            InlineKeyboardButton("😢", callback_data=f"react_{confession_number}_sad"),
            InlineKeyboardButton("🔥", callback_data=f"react_{confession_number}_fire"),
            InlineKeyboardButton("💬 Reply", url=f"https://t.me/{BOT_USERNAME}?start=reply_{confession_number}"),
        ]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_confessor_hash(confession_number):
    """Get the user_hash of the original confessor"""
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    c.execute("SELECT user_hash FROM confessions WHERE confession_number = ?", (confession_number,))
    result = c.fetchone()
    conn.close()
    return result[0] if result else None

def notify_confessor_of_reply(context, confession_number, reply_id, username, reply_text):
    """Notify the original confessor about a new reply"""
    confessor_hash = get_confessor_hash(confession_number)
    if not confessor_hash:
        return
    
    # Get confessor's user_id from application data
    user_data = context.application.bot_data.get('user_hash_mapping', {})
    confessor_id = user_data.get(confessor_hash)
    
    if not confessor_id:
        return
    
    notification_text = (
        f"💬 **New Reply to Your Confession #{confession_number}**\n\n"
        f"**@{username}:** {reply_text}\n\n"
        f"👉 Want to chat privately with this person?"
    )
    
    keyboard = [[
        InlineKeyboardButton("💭 Start Private Chat", callback_data=f"startchat_{reply_id}")
    ]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    try:
        asyncio.create_task(context.bot.send_message(
            chat_id=confessor_id,
            text=notification_text,
            reply_markup=reply_markup,
            parse_mode=ParseMode.MARKDOWN
        ))
    except Exception as e:
        logging.error(f"Failed to notify confessor: {e}")

def update_post_reactions(confession_number, text, media_type=None):
    """Update the reaction display on a post"""
    reactions = get_reaction_counts(confession_number)
    reply_count = get_reply_count(confession_number)
    
    reaction_text = "\n\n\n"
    emoji_map = {
        'love': '❤️',
        'funny': '😂',
        'wow': '😮',
        'sad': '😢',
        'fire': '🔥'
    }
    
    if reactions:
        for reaction, count in reactions.items():
            emoji = emoji_map.get(reaction, '👍')
            reaction_text += f"{emoji}{count}  ·  "
    else:
        reaction_text += "No reactions yet"
    
    if reply_count > 0:
        reaction_text += f"\n💬 {reply_count} replies"
    
    return text + reaction_text

# Command handlers
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command"""
    user = update.effective_user
    
    # Store user_id to user_hash mapping in bot_data
    if 'user_hash_mapping' not in context.application.bot_data:
        context.application.bot_data['user_hash_mapping'] = {}
    
    user_hash = hash_user_id(user.id)
    context.application.bot_data['user_hash_mapping'][user_hash] = user.id
    
    if is_banned(user.id):
        await update.message.reply_text("❌ You have been banned from using this bot.")
        return
    
    # Check if starting with reply deep link
    if context.args and context.args[0].startswith('reply_'):
        confession_number = int(context.args[0].split('_')[1])
        context.user_data['reply_to_confession'] = confession_number
        
        await update.message.reply_text(
            f"💬 **Replying to Confession #{confession_number}**\n\n"
            "First, choose a username for your reply (e.g., 'Anonymous', 'Curious', 'Friend'):\n\n"
            "This username will be shown with your reply.",
            parse_mode=ParseMode.MARKDOWN
        )
        return AWAITING_REPLY_USERNAME
    
    welcome_text = f"""
👋 Welcome to the Confession Bot, {user.first_name}!

📝 **How it works:**
1. Submit your anonymous confession using /submit
2. Text confessions are posted instantly!
3. Media confessions need admin approval
4. Your identity remains completely anonymous
5. Others can react and reply to your confession!

📌 **Commands:**
/submit - Submit a new confession
/myreplies - View replies to your confessions
/rules - Read the rules
/stats - View bot statistics
/help - Show this message

🎭 **Interactive Features:**
• React with emotions (❤️ 😂 😮 😢 🔥)
• Reply to confessions with custom usernames
• See real-time reaction counts
• Start private chats with repliers! 💭

⚠️ **Rate Limit:** Max 5 submissions per hour
"""
    
    await update.message.reply_text(welcome_text, parse_mode=ParseMode.MARKDOWN)

async def rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show rules"""
    rules_text = """
📋 **CONFESSION RULES**

✅ **Allowed:**
- Personal stories and experiences
- Advice requests
- Positive confessions
- Humor and memes
- Anonymous replies to confessions

❌ **NOT Allowed:**
- Hate speech or discrimination
- Doxxing or revealing identities
- Illegal content
- Spam or advertisements
- Harassment or bullying
- NSFW content (if applicable)

💬 **Reply Guidelines:**
- Be respectful and supportive
- No personal attacks
- Keep it constructive
- Choose appropriate usernames

📝 **Auto-Post:**
- Text confessions → Posted instantly
- Media confessions → Need approval

⚠️ Breaking rules may result in a ban.
"""
    await update.message.reply_text(rules_text, parse_mode=ParseMode.MARKDOWN)

async def submit_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start confession submission"""
    user = update.effective_user
    
    if is_banned(user.id):
        await update.message.reply_text("❌ You have been banned from using this bot.")
        return ConversationHandler.END
    
    if not check_rate_limit(user.id):
        await update.message.reply_text(
            "⏳ You've reached the rate limit (5 confessions per hour). Please try again later."
        )
        return ConversationHandler.END
    
    await update.message.reply_text(
        "📝 **Send me your confession:**\n\n"
        "• Text messages → Posted instantly! ⚡\n"
        "• Photos/Videos/Audio → Need admin approval 🔍\n\n"
        "Type /cancel to cancel.\n\n"
        "⚠️ Remember: Follow the rules!",
        parse_mode=ParseMode.MARKDOWN
    )
    
    return AWAITING_CONFESSION

async def receive_confession(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Receive and store confession"""
    user = update.effective_user
    message = update.message
    
    # Store user mapping
    if 'user_hash_mapping' not in context.application.bot_data:
        context.application.bot_data['user_hash_mapping'] = {}
    
    user_hash = hash_user_id(user.id)
    context.application.bot_data['user_hash_mapping'][user_hash] = user.id
    
    # Extract confession content
    text = message.text or message.caption or ""
    media_type = None
    media_id = None
    
    if message.photo:
        media_type = "photo"
        media_id = message.photo[-1].file_id
    elif message.video:
        media_type = "video"
        media_id = message.video.file_id
    elif message.voice:
        media_type = "voice"
        media_id = message.voice.file_id
    elif message.audio:
        media_type = "audio"
        media_id = message.audio.file_id
    elif message.document:
        media_type = "document"
        media_id = message.document.file_id
    
    if not text and not media_type:
        await update.message.reply_text("❌ Please send a valid confession (text or media).")
        return AWAITING_CONFESSION
    
    # Store in database
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    
    # Check if it's text-only (auto-approve) or media (needs approval)
    if media_type:
        # Media needs approval
        status = 'pending'
        c.execute("""INSERT INTO confessions 
                     (user_hash, text, media_type, media_id, submission_time, status) 
                     VALUES (?, ?, ?, ?, ?, ?)""",
                 (user_hash, text, media_type, media_id, datetime.now().isoformat(), status))
        
        confession_id = c.lastrowid
        conn.commit()
        conn.close()
        
        update_stats('total_submissions')
        
        # Notify admins
        keyboard = [
            [
                InlineKeyboardButton("✅ Approve", callback_data=f"approve_{confession_id}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"reject_{confession_id}")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        admin_message = f"📩 **New Media Confession #{confession_id}**\n\n{text[:500]}"
        if len(text) > 500:
            admin_message += "..."
        
        for admin_id in ADMIN_IDS:
            try:
                if media_type == "photo":
                    await context.bot.send_photo(
                        chat_id=admin_id,
                        photo=media_id,
                        caption=admin_message,
                        reply_markup=reply_markup,
                        parse_mode=ParseMode.MARKDOWN
                    )
                elif media_type == "video":
                    await context.bot.send_video(
                        chat_id=admin_id,
                        video=media_id,
                        caption=admin_message,
                        reply_markup=reply_markup,
                        parse_mode=ParseMode.MARKDOWN
                    )
                elif media_type in ["voice", "audio"]:
                    await context.bot.send_message(
                        chat_id=admin_id,
                        text=admin_message + "\n\n[Audio/Voice message attached]",
                        reply_markup=reply_markup,
                        parse_mode=ParseMode.MARKDOWN
                    )
                else:
                    await context.bot.send_message(
                        chat_id=admin_id,
                        text=admin_message,
                        reply_markup=reply_markup,
                        parse_mode=ParseMode.MARKDOWN
                    )
            except Exception as e:
                logging.error(f"Failed to notify admin {admin_id}: {e}")
        
        await update.message.reply_text(
            "✅ **Media confession submitted!**\n\n"
            "Your confession is in the moderation queue. "
            "You'll be notified once approved! 🔍"
        )
        
    else:
        # Text-only: Auto-approve and post after 5 seconds delay
        confession_number = get_next_confession_number()
        status = 'approved'
        
        c.execute("""INSERT INTO confessions 
                     (user_hash, text, media_type, media_id, submission_time, status, approval_time, confession_number) 
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                 (user_hash, text, None, None, datetime.now().isoformat(), status, datetime.now().isoformat(), confession_number))
        
        confession_id = c.lastrowid
        conn.commit()
        
        update_stats('total_submissions')
        update_stats('approved_confessions')
        
        # Notify user that it will be posted soon
        await update.message.reply_text(
            f"✅ **Confession received!**\n\n"
            f"Your confession will be posted to the channel in 5 seconds... ⏳"
        )
        
        # Wait 5 seconds before posting
        await asyncio.sleep(5)
        
        # Post to channel after delay
        post_text = f"Confession #{confession_number}\n\n{text}"
        reply_markup = create_interactive_buttons(confession_number)
        
        try:
            sent_message = await context.bot.send_message(
                chat_id=CHANNEL_ID,
                text=post_text,
                reply_markup=reply_markup
            )
            
            # Store message ID for later updates
            c.execute("UPDATE confessions SET channel_message_id = ? WHERE id = ?",
                     (sent_message.message_id, confession_id))
            conn.commit()
            
            # Send final confirmation
            await context.bot.send_message(
                chat_id=user.id,
                text=f"🎉 **Confession #{confession_number} posted!**\n\n"
                     f"Check the channel to see reactions and replies!\n\n"
                     f"Thank you for using our bot! 💙"
            )
            
        except Exception as e:
            await context.bot.send_message(
                chat_id=user.id,
                text=f"❌ Error posting to channel: {e}"
            )
            logging.error(f"Channel post error: {e}")
        
        conn.close()
    
    return ConversationHandler.END

async def handle_reply_username(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Receive username for reply"""
    username = update.message.text.strip()
    
    if len(username) > 20:
        await update.message.reply_text("❌ Username too long! Please use max 20 characters.")
        return AWAITING_REPLY_USERNAME
    
    context.user_data['reply_username'] = username
    
    await update.message.reply_text(
        f"✅ Username set: **{username}**\n\n"
        f"Now send your reply message:\n"
        f"(Text only)\n\n"
        f"Type /cancel to cancel.",
        parse_mode=ParseMode.MARKDOWN
    )
    
    return AWAITING_REPLY_MESSAGE

async def receive_reply_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Receive the actual reply message"""
    user = update.effective_user
    confession_number = context.user_data.get('reply_to_confession')
    username = context.user_data.get('reply_username', 'Anonymous')
    
    # Store replier's mapping
    if 'user_hash_mapping' not in context.application.bot_data:
        context.application.bot_data['user_hash_mapping'] = {}
    
    user_hash = hash_user_id(user.id)
    context.application.bot_data['user_hash_mapping'][user_hash] = user.id
    
    reply_text = update.message.text
    
    if not reply_text:
        await update.message.reply_text("❌ Please send a text reply.")
        return AWAITING_REPLY_MESSAGE
    
    # Store reply in database - auto-approve text replies
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    
    c.execute("""INSERT INTO replies 
                 (confession_number, user_hash, username, reply_text, submission_time, status, approval_time) 
                 VALUES (?, ?, ?, ?, ?, 'approved', ?)""",
             (confession_number, user_hash, username, reply_text, datetime.now().isoformat(), datetime.now().isoformat()))
    
    reply_id = c.lastrowid
    conn.commit()
    
    # Post reply to channel immediately
    reply_message = f"💬 **Reply to Confession #{confession_number}**\n\n**@{username}:** {reply_text}"
    
    try:
        sent_msg = await context.bot.send_message(
            chat_id=CHANNEL_ID,
            text=reply_message
        )
        
        c.execute("UPDATE replies SET channel_message_id = ? WHERE id = ?",
                 (sent_msg.message_id, reply_id))
        conn.commit()
        
        # Notify the original confessor
        notify_confessor_of_reply(context, confession_number, reply_id, username, reply_text)
        
        await update.message.reply_text(
            f"✅ **Your reply posted as @{username}!** 💬\n\n"
            f"Check the channel to see your reply! 🎉\n\n"
            f"💡 The confessor can now start a private chat with you!"
        )
    except Exception as e:
        await update.message.reply_text(f"❌ Error posting reply: {e}")
    
    conn.close()
    context.user_data.clear()
    return ConversationHandler.END

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cancel conversation"""
    await update.message.reply_text("❌ Cancelled. Use /submit to try again.")
    context.user_data.clear()
    return ConversationHandler.END

async def my_replies(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show replies to user's confessions"""
    user = update.effective_user
    user_hash = hash_user_id(user.id)
    
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    
    # Get user's confessions with replies
    c.execute("""SELECT DISTINCT c.confession_number, c.text 
                 FROM confessions c
                 JOIN replies r ON c.confession_number = r.confession_number
                 WHERE c.user_hash = ? AND r.status = 'approved'
                 ORDER BY c.confession_number DESC
                 LIMIT 10""", (user_hash,))
    
    confessions = c.fetchall()
    
    if not confessions:
        await update.message.reply_text(
            "📭 No replies to your confessions yet!\n\n"
            "Submit a confession using /submit and wait for people to reply! 💬"
        )
        conn.close()
        return
    
    for confession_number, confession_text in confessions:
        # Get all replies for this confession
        c.execute("""SELECT id, username, reply_text 
                     FROM replies 
                     WHERE confession_number = ? AND status = 'approved'
                     ORDER BY submission_time DESC""", (confession_number,))
        
        replies = c.fetchall()
        
        confession_preview = confession_text[:50] + "..." if len(confession_text) > 50 else confession_text
        
        message = f"📝 **Your Confession #{confession_number}**\n_{confession_preview}_\n\n"
        message += f"💬 **{len(replies)} Replies:**\n\n"
        
        keyboard = []
        for reply_id, username, reply_text in replies[:5]:  # Show max 5 replies
            reply_preview = reply_text[:30] + "..." if len(reply_text) > 30 else reply_text
            message += f"**@{username}:** {reply_preview}\n"
            keyboard.append([InlineKeyboardButton(
                f"💭 Chat with @{username}",
                callback_data=f"startchat_{reply_id}"
            )])
        
        if len(replies) > 5:
            message += f"\n_...and {len(replies) - 5} more replies_"
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        try:
            await update.message.reply_text(
                message,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=reply_markup
            )
        except Exception as e:
            logging.error(f"Error sending replies: {e}")
    
    conn.close()

async def handle_start_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle starting a private chat with a replier"""
    query = update.callback_query
    user = query.from_user
    
    if is_banned(user.id):
        await query.answer("❌ You're banned!", show_alert=True)
        return
    
    await query.answer()
    
    data = query.data
    reply_id = int(data.split('_')[1])
    
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    
    # Get reply details
    c.execute("""SELECT confession_number, user_hash, username 
                 FROM replies WHERE id = ?""", (reply_id,))
    result = c.fetchone()
    
    if not result:
        await query.edit_message_text("❌ Reply not found.")
        conn.close()
        return
    
    confession_number, replier_hash, replier_username = result
    
    # Verify this user is the confessor
    confessor_hash = hash_user_id(user.id)
    actual_confessor_hash = get_confessor_hash(confession_number)
    
    if confessor_hash != actual_confessor_hash:
        await query.answer("❌ You can only chat with repliers to YOUR confessions!", show_alert=True)
        return
    
    # Check if chat already exists
    c.execute("""SELECT id FROM private_chats 
                 WHERE confession_number = ? AND replier_hash = ? AND status = 'active'""",
             (confession_number, replier_hash))
    
    existing_chat = c.fetchone()
    
    if not existing_chat:
        # Create new chat session
        c.execute("""INSERT INTO private_chats 
                     (confession_number, confessor_hash, replier_hash, reply_id, started_time, last_message_time)
                     VALUES (?, ?, ?, ?, ?, ?)""",
                 (confession_number, confessor_hash, replier_hash, reply_id, 
                  datetime.now().isoformat(), datetime.now().isoformat()))
        chat_id = c.lastrowid
        conn.commit()
    else:
        chat_id = existing_chat[0]
    
    # Store chat session in user_data
    context.user_data['in_private_chat'] = chat_id
    context.user_data['chat_role'] = 'confessor'
    context.user_data['chat_with_username'] = replier_username
    
    # Notify replier
    user_data = context.application.bot_data.get('user_hash_mapping', {})
    replier_id = user_data.get(replier_hash)
    
    if replier_id:
        try:
            await context.bot.send_message(
                chat_id=replier_id,
                text=f"💭 **The confessor wants to chat with you!**\n\n"
                     f"From Confession #{confession_number}\n\n"
                     f"Reply to this message to start chatting!\n"
                     f"Type /endchat to end the conversation.",
                parse_mode=ParseMode.MARKDOWN
            )
        except Exception as e:
            logging.error(f"Failed to notify replier: {e}")
    
    await query.edit_message_text(
        f"💭 **Private chat started with @{replier_username}!**\n\n"
        f"Send your message below. The replier will be notified.\n"
        f"Your identity remains anonymous. 🎭\n\n"
        f"Type /endchat to end the conversation.",
        parse_mode=ParseMode.MARKDOWN
    )
    
    conn.close()

async def handle_private_chat_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle messages in private chat"""
    user = update.effective_user
    message = update.message
    
    # Check if user is in a private chat
    chat_id = context.user_data.get('in_private_chat')
    user_hash = hash_user_id(user.id)
    
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    
    # If user doesn't have chat_id in their context, check if they're a replier in any active chat
    if not chat_id:
        c.execute("""SELECT id, confession_number, confessor_hash, replier_hash 
                     FROM private_chats 
                     WHERE (confessor_hash = ? OR replier_hash = ?) AND status = 'active'""",
                 (user_hash, user_hash))
        result = c.fetchone()
        
        if result:
            chat_id = result[0]
            confession_number = result[1]
            confessor_hash = result[2]
            replier_hash = result[3]
            
            # Initialize user's context
            context.user_data['in_private_chat'] = chat_id
            if user_hash == confessor_hash:
                context.user_data['chat_role'] = 'confessor'
                # Get replier username
                c.execute("SELECT username FROM replies WHERE confession_number = ? AND user_hash = ?",
                         (confession_number, replier_hash))
                username_result = c.fetchone()
                if username_result:
                    context.user_data['chat_with_username'] = username_result[0]
            else:
                context.user_data['chat_role'] = 'replier'
        else:
            conn.close()
            return  # Not in any private chat, ignore
    
    role = context.user_data.get('chat_role')
    
    # Get chat details
    c.execute("""SELECT confession_number, confessor_hash, replier_hash, status 
                 FROM private_chats WHERE id = ?""", (chat_id,))
    result = c.fetchone()
    
    if not result or result[3] != 'active':
        await message.reply_text("❌ This chat is no longer active.")
        context.user_data.clear()
        conn.close()
        return
    
    confession_number, confessor_hash, replier_hash, status = result
    
    # Determine sender and receiver
    if user_hash == confessor_hash:
        receiver_hash = replier_hash
        sender_label = "Confessor"
        receiver_label = context.user_data.get('chat_with_username', 'Replier')
    elif user_hash == replier_hash:
        receiver_hash = confessor_hash
        sender_label = context.user_data.get('chat_with_username', 'Replier')
        receiver_label = "Confessor"
    else:
        conn.close()
        return
    
    # Update last message time
    c.execute("UPDATE private_chats SET last_message_time = ? WHERE id = ?",
             (datetime.now().isoformat(), chat_id))
    conn.commit()
    conn.close()
    
    # Forward message to other user
    user_data = context.application.bot_data.get('user_hash_mapping', {})
    receiver_id = user_data.get(receiver_hash)
    
    if receiver_id:
        try:
            forwarded_message = f"💭 **{sender_label}:** {message.text}"
            
            await context.bot.send_message(
                chat_id=receiver_id,
                text=forwarded_message,
                parse_mode=ParseMode.MARKDOWN
            )
            
            await message.reply_text("✅ Message sent!")
            
        except Exception as e:
            await message.reply_text(f"❌ Failed to send message: {e}")
            logging.error(f"Failed to forward message: {e}")
    else:
        await message.reply_text("❌ The other user is not available.")

async def end_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """End private chat"""
    user = update.effective_user
    chat_id = context.user_data.get('in_private_chat')
    
    if not chat_id:
        await update.message.reply_text("❌ You're not in a private chat.")
        return
    
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    
    c.execute("UPDATE private_chats SET status = 'ended' WHERE id = ?", (chat_id,))
    conn.commit()
    conn.close()
    
    await update.message.reply_text(
        "✅ **Private chat ended.**\n\n"
        "Thank you for using our anonymous chat feature! 💙"
    )
    
    context.user_data.clear()

async def handle_reaction(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle reaction button clicks"""
    query = update.callback_query
    user = query.from_user
    
    if is_banned(user.id):
        await query.answer("❌ You're banned!", show_alert=True)
        return
    
    data = query.data
    
    if data.startswith("react_"):
        _, confession_number, reaction = data.split('_')
        confession_number = int(confession_number)
        
        conn = sqlite3.connect('confessions.db')
        c = conn.cursor()
        user_hash = hash_user_id(user.id)
        
        # Try to add reaction (will fail if already reacted)
        try:
            c.execute("""INSERT INTO reactions 
                         (confession_number, user_hash, reaction, timestamp) 
                         VALUES (?, ?, ?, ?)""",
                     (confession_number, user_hash, reaction, datetime.now().isoformat()))
            conn.commit()
            
            # Update the post with new reaction counts
            c.execute("SELECT text, media_type, channel_message_id FROM confessions WHERE confession_number = ?", 
                     (confession_number,))
            result = c.fetchone()
            
            if result:
                text, media_type, msg_id = result
                updated_text = update_post_reactions(confession_number, f"Confession #{confession_number}\n\n{text}", media_type)
                
                try:
                    if media_type:
                        await context.bot.edit_message_caption(
                            chat_id=CHANNEL_ID,
                            message_id=msg_id,
                            caption=updated_text,
                            reply_markup=create_interactive_buttons(confession_number)
                        )
                    else:
                        await context.bot.edit_message_text(
                            chat_id=CHANNEL_ID,
                            message_id=msg_id,
                            text=updated_text,
                            reply_markup=create_interactive_buttons(confession_number)
                        )
                except Exception as e:
                    logging.error(f"Error updating post: {e}")
            
            emoji_map = { '❤️',  '😂',  '😮',  '😢',  '🔥'}
            await query.answer(f"Reacted with {emoji_map.get(reaction, '👍')}!")
            
        except sqlite3.IntegrityError:
            await query.answer("You already reacted to this confession!", show_alert=True)
        
        conn.close()

async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle admin approval/rejection"""
    query = update.callback_query
    user = query.from_user
    
    if not is_admin(user.id):
        await query.answer("❌ You're not authorized!", show_alert=True)
        return
    
    await query.answer()
    
    data = query.data
    action, confession_id = data.split('_')
    confession_id = int(confession_id)
    
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    
    c.execute("SELECT * FROM confessions WHERE id = ?", (confession_id,))
    confession = c.fetchone()
    
    if not confession:
        await query.edit_message_text("❌ Confession not found.")
        conn.close()
        return
    
    if action == "approve":
        confession_number = get_next_confession_number()
        c.execute("""UPDATE confessions 
                     SET status = 'approved', 
                         approval_time = ?, 
                         confession_number = ?,
                         admin_id = ?
                     WHERE id = ?""",
                 (datetime.now().isoformat(), confession_number, user.id, confession_id))
        conn.commit()
        
        # Post to channel with interactive buttons
        text = confession[2]
        media_type = confession[3]
        media_id = confession[4]
        
        post_text = f"Confession #{confession_number}\n\n{text}"
        reply_markup = create_interactive_buttons(confession_number)
        
        try:
            sent_message = None
            if media_type == "photo":
                sent_message = await context.bot.send_photo(
                    chat_id=CHANNEL_ID,
                    photo=media_id,
                    caption=post_text,
                    reply_markup=reply_markup
                )
            elif media_type == "video":
                sent_message = await context.bot.send_video(
                    chat_id=CHANNEL_ID,
                    video=media_id,
                    caption=post_text,
                    reply_markup=reply_markup
                )
            elif media_type == "voice":
                sent_message = await context.bot.send_voice(
                    chat_id=CHANNEL_ID,
                    voice=media_id,
                    caption=post_text,
                    reply_markup=reply_markup
                )
            elif media_type == "audio":
                sent_message = await context.bot.send_audio(
                    chat_id=CHANNEL_ID,
                    audio=media_id,
                    caption=post_text,
                    reply_markup=reply_markup
                )
            
            # Store message ID for later updates
            if sent_message:
                c.execute("UPDATE confessions SET channel_message_id = ? WHERE id = ?",
                         (sent_message.message_id, confession_id))
                conn.commit()
            
            update_stats('approved_confessions')
            await query.edit_message_text(
                f"✅ Confession #{confession_number} approved and posted!"
            )
        except Exception as e:
            await query.edit_message_text(f"❌ Error posting to channel: {e}")
            logging.error(f"Channel post error: {e}")
    
    elif action == "reject":
        c.execute("UPDATE confessions SET status = 'rejected', admin_id = ? WHERE id = ?",
                 (user.id, confession_id))
        conn.commit()
        update_stats('rejected_confessions')
        await query.edit_message_text(f"❌ Confession #{confession_id} rejected.")
    
    conn.close()

async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show statistics"""
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    
    c.execute("SELECT value FROM stats WHERE key = 'total_submissions'")
    total = c.fetchone()
    total = total[0] if total else 0
    
    c.execute("SELECT value FROM stats WHERE key = 'approved_confessions'")
    approved = c.fetchone()
    approved = approved[0] if approved else 0
    
    c.execute("SELECT value FROM stats WHERE key = 'rejected_confessions'")
    rejected = c.fetchone()
    rejected = rejected[0] if rejected else 0
    
    c.execute("SELECT COUNT(*) FROM confessions WHERE status = 'pending'")
    pending = c.fetchone()[0]
    
    c.execute("SELECT COUNT(*) FROM reactions")
    total_reactions = c.fetchone()[0]
    
    c.execute("SELECT COUNT(*) FROM replies WHERE status = 'approved'")
    total_replies = c.fetchone()[0]
    
    c.execute("SELECT COUNT(*) FROM private_chats WHERE status = 'active'")
    active_chats = c.fetchone()[0]
    
    conn.close()
    
    stats_text = f"""
📊 **Bot Statistics**

📝 Total Submissions: {total}
✅ Approved: {approved}
❌ Rejected: {rejected}
⏳ Pending: {pending}
📈 Approval Rate: {(approved/total*100 if total > 0 else 0):.1f}%

🎭 **Engagement:**
❤️ Total Reactions: {total_reactions}
💬 Total Replies: {total_replies}
💭 Active Private Chats: {active_chats}

⚡ Text confessions are posted instantly!
"""
    
    await update.message.reply_text(stats_text, parse_mode=ParseMode.MARKDOWN)

async def admin_pending(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show pending confessions (admin only)"""
    user = update.effective_user
    
    if not is_admin(user.id):
        await update.message.reply_text("❌ This command is for admins only.")
        return
    
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    c.execute("SELECT id, text, submission_time FROM confessions WHERE status = 'pending' ORDER BY submission_time DESC LIMIT 10")
    confessions = c.fetchall()
    conn.close()
    
    if not confessions:
        await update.message.reply_text("✅ No pending confessions!")
        return
    
    text = "📋 **Pending Confessions:**\n\n"
    for conf in confessions:
        conf_id, conf_text, time = conf
        text += f"**#{conf_id}** - {conf_text[:50]}...\n"
        text += f"📅 {time}\n\n"
    
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

async def admin_ban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Ban a user (admin only)"""
    user = update.effective_user
    
    if not is_admin(user.id):
        await update.message.reply_text("❌ This command is for admins only.")
        return
    
    if len(context.args) < 1:
        await update.message.reply_text("Usage: /ban <confession_id> [reason]")
        return
    
    confession_id = int(context.args[0])
    reason = " ".join(context.args[1:]) if len(context.args) > 1 else "No reason provided"
    
    conn = sqlite3.connect('confessions.db')
    c = conn.cursor()
    c.execute("SELECT user_hash FROM confessions WHERE id = ?", (confession_id,))
    result = c.fetchone()
    
    if not result:
        await update.message.reply_text("❌ Confession not found.")
        conn.close()
        return
    
    user_hash = result[0]
    c.execute("INSERT OR REPLACE INTO banned_users (user_hash, reason, ban_time) VALUES (?, ?, ?)",
             (user_hash, reason, datetime.now().isoformat()))
    conn.commit()
    conn.close()
    
    await update.message.reply_text(f"✅ User banned successfully.\nReason: {reason}")

# Main function
def main():
    """Start the bot"""
    init_db()
    
    # Create application
    application = Application.builder().token(BOT_TOKEN).build()
    
    # Conversation handler for confession submission
    confession_handler = ConversationHandler(
        entry_points=[CommandHandler('submit', submit_start)],
        states={
            AWAITING_CONFESSION: [
                MessageHandler(
                    filters.TEXT | filters.PHOTO | filters.VIDEO | filters.VOICE | filters.AUDIO | filters.Document.ALL,
                    receive_confession
                )
            ]
        },
        fallbacks=[CommandHandler('cancel', cancel)]
    )
    
    # Conversation handler for replies via deep link
    reply_handler = ConversationHandler(
        entry_points=[CommandHandler('start', start)],
        states={
            AWAITING_REPLY_USERNAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_reply_username)
            ],
            AWAITING_REPLY_MESSAGE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_reply_message)
            ]
        },
        fallbacks=[CommandHandler('cancel', cancel)]
    )
    
    # Add handlers
    application.add_handler(reply_handler)
    application.add_handler(CommandHandler('help', start))
    application.add_handler(CommandHandler('rules', rules))
    application.add_handler(CommandHandler('stats', stats))
    application.add_handler(CommandHandler('myreplies', my_replies))
    application.add_handler(CommandHandler('endchat', end_chat))
    application.add_handler(CommandHandler('pending', admin_pending))
    application.add_handler(CommandHandler('ban', admin_ban))
    application.add_handler(confession_handler)
    
    # Callback handlers
    application.add_handler(CallbackQueryHandler(handle_reaction, pattern=r'^react_'))
    application.add_handler(CallbackQueryHandler(handle_start_chat, pattern=r'^startchat_'))
    application.add_handler(CallbackQueryHandler(admin_callback, pattern=r'^(approve_|reject_)'))
    
    # Private chat message handler
    application.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        handle_private_chat_message
    ))
    
    # Start bot
    logging.basicConfig(
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        level=logging.INFO
    )
    
    print("🤖 Bot is running...")
    print("✨ Interactive features enabled!")
    print("📊 Reactions: ❤️ 😂 😮 😢 🔥")
    print("💬 Reply system with usernames: Active")
    print("💭 Private chat between confessor & repliers: Active")
    print("⏳ Text confessions: Posted after 5 seconds")
    print("🔍 Media confessions: Need approval")
    print(f"🔗 Bot username: @{BOT_USERNAME}")
    application.run_polling()

if __name__ == '__main__':
    main()
