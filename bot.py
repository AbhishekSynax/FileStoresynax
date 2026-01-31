import asyncio
import os
import sys
import logging
import subprocess
import psutil
import sqlite3
import hashlib
import json
import zipfile
import tempfile
import shutil
import uuid
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiohttp import web
import aiohttp
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

TOKEN = os.getenv('BOT_TOKEN')
OWNER_ID_STR = os.getenv('OWNER_ID')
YOUR_USERNAME = os.getenv('YOUR_USERNAME')

if not TOKEN:
    logger.error("BOT_TOKEN not found in environment variables!")
    raise ValueError("BOT_TOKEN is required. Please set it in .env file.")

if not OWNER_ID_STR:
    logger.error("OWNER_ID not found in environment variables!")
    raise ValueError("OWNER_ID is required. Please set it in .env file.")

try:
    OWNER_ID = int(OWNER_ID_STR)
except ValueError:
    logger.error("OWNER_ID must be a valid integer!")
    raise

YOUR_USERNAME = YOUR_USERNAME or '@GOAT_NG'

BASE_DIR = Path(__file__).parent.absolute()
UPLOAD_BOTS_DIR = BASE_DIR / 'upload_bots'
DATABASE_PATH = BASE_DIR / 'bot_data.db'

# Create necessary directories
UPLOAD_BOTS_DIR.mkdir(exist_ok=True)

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# Global variables
user_files = {}
banned_users = set()
active_users = set()
bot_stats = {'total_uploads': 0, 'total_downloads': 0, 'total_runs': 0}
bot_scripts = {}
shared_links = {}  # New dictionary to store shared links

# FSM States
class UploadStates(StatesGroup):
    waiting_for_file = State()

def init_db():
    logger.info(f"Initializing database at: {DATABASE_PATH}")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        
        # Create tables
        c.execute('''CREATE TABLE IF NOT EXISTS user_files
                     (user_id INTEGER, file_name TEXT, file_type TEXT, upload_date TEXT, file_size INTEGER,
                      PRIMARY KEY (user_id, file_name))''')
        c.execute('''CREATE TABLE IF NOT EXISTS active_users
                     (user_id INTEGER PRIMARY KEY, join_date TEXT, last_active TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS banned_users
                     (user_id INTEGER PRIMARY KEY, banned_date TEXT, reason TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS bot_stats
                     (stat_name TEXT PRIMARY KEY, stat_value INTEGER)''')
        # New table for shared links
        c.execute('''CREATE TABLE IF NOT EXISTS shared_links
                     (link_id TEXT PRIMARY KEY, user_id INTEGER, file_name TEXT, created_date TEXT, 
                      access_count INTEGER DEFAULT 0, max_access INTEGER DEFAULT -1)''')
        
        # Initialize stats
        for stat in ['total_uploads', 'total_downloads', 'total_runs']:
            c.execute('INSERT OR IGNORE INTO bot_stats (stat_name, stat_value) VALUES (?, 0)', (stat,))
        
        conn.commit()
        conn.close()
        logger.info("Database initialized successfully.")
    except Exception as e:
        logger.error(f"Database initialization error: {e}", exc_info=True)

def load_data():
    logger.info("Loading data from database...")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        
        # Load user files
        c.execute('SELECT user_id, file_name, file_type, upload_date, file_size FROM user_files')
        for user_id, file_name, file_type, upload_date, file_size in c.fetchall():
            if user_id not in user_files:
                user_files[user_id] = []
            user_files[user_id].append((file_name, file_type, upload_date, file_size))
        
        # Load active users
        c.execute('SELECT user_id FROM active_users')
        active_users.update(user_id for (user_id,) in c.fetchall())
        
        # Load banned users
        c.execute('SELECT user_id FROM banned_users')
        banned_users.update(user_id for (user_id,) in c.fetchall())
        
        # Load bot stats
        c.execute('SELECT stat_name, stat_value FROM bot_stats')
        for stat_name, stat_value in c.fetchall():
            bot_stats[stat_name] = stat_value
        
        # Load shared links
        c.execute('SELECT link_id, user_id, file_name, created_date, access_count, max_access FROM shared_links')
        for link_id, user_id, file_name, created_date, access_count, max_access in c.fetchall():
            shared_links[link_id] = {
                'user_id': user_id,
                'file_name': file_name,
                'created_date': created_date,
                'access_count': access_count,
                'max_access': max_access
            }
        
        conn.close()
        logger.info(f"Data loaded: {len(active_users)} users, {len(banned_users)} banned, {len(shared_links)} shared links.")
    except Exception as e:
        logger.error(f"Error loading data: {e}", exc_info=True)

# Initialize database and load data
init_db()
load_data()

def get_main_keyboard(user_id):
    is_owner = user_id == OWNER_ID
    
    if is_owner:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file"),
             InlineKeyboardButton(text="📁 My Files", callback_data="check_files")],
            [InlineKeyboardButton(text="🔍 Search Files", callback_data="search_files"),
             InlineKeyboardButton(text="📊 My Stats", callback_data="statistics")],
            [InlineKeyboardButton(text="⚡ Bot Speed", callback_data="bot_speed"),
             InlineKeyboardButton(text="ℹ️ Help", callback_data="help_info")],
            [InlineKeyboardButton(text="👑 Admin Panel", callback_data="admin_panel"),
             InlineKeyboardButton(text="💬 Contact", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")]
        ])
    else:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file"),
             InlineKeyboardButton(text="📁 My Files", callback_data="check_files")],
            [InlineKeyboardButton(text="🔍 Search Files", callback_data="search_files"),
             InlineKeyboardButton(text="📊 My Stats", callback_data="statistics")],
            [InlineKeyboardButton(text="⚡ Bot Speed", callback_data="bot_speed"),
             InlineKeyboardButton(text="ℹ️ Help", callback_data="help_info")],
            [InlineKeyboardButton(text="💬 Contact Owner", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")]
        ])
    return keyboard

def get_admin_panel_keyboard():
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 Total Users", callback_data="admin_total_users"),
         InlineKeyboardButton(text="📁 Total Files", callback_data="admin_total_files")],
        [InlineKeyboardButton(text="🚀 Running Scripts", callback_data="admin_running_scripts"),
         InlineKeyboardButton(text="📊 Bot Stats", callback_data="admin_analytics")],
        [InlineKeyboardButton(text="🚫 Ban User", callback_data="admin_ban_user"),
         InlineKeyboardButton(text="✅ Unban User", callback_data="admin_unban_user")],
        [InlineKeyboardButton(text="📢 Broadcast", callback_data="broadcast"),
         InlineKeyboardButton(text="🗑️ Clean Files", callback_data="admin_clean_files")],
        [InlineKeyboardButton(text="💾 Backup DB", callback_data="admin_backup_db"),
         InlineKeyboardButton(text="🔄 Restart Bot", callback_data="admin_restart_bot")],
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    return keyboard

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    # Check if this is a shared link
    args = message.text.split()
    if len(args) > 1 and args[1].startswith("share_"):
        link_id = args[1][6:]  # Remove "share_" prefix
        await handle_shared_link(message, link_id)
        return
    
    # Otherwise, proceed with normal start
    user_id = message.from_user.id
    
    if user_id in banned_users:
        await message.answer("🚫 <b>You are banned from using this bot!</b>", parse_mode="HTML")
        return
    
    active_users.add(user_id)
    
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        now = datetime.now().isoformat()
        c.execute('INSERT OR REPLACE INTO active_users (user_id, join_date, last_active) VALUES (?, ?, ?)', 
                  (user_id, now, now))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Error saving active user: {e}")
    
    welcome_text = f"""
╔═══════════════════════╗
    🌟 <b>FILE HOST BOT</b> 🌟
╚═══════════════════════╝

👋 <b>Hi,</b> {message.from_user.full_name}!

🆔 <b>Your ID:</b> <code>{user_id}</code>
📦 <b>Status:</b> Active User ✅

━━━━━━━━━━━━━━━━━━━━
<b>🎯 FEATURES:</b>

📤 <b>Upload Files</b> - Upload any file
📁 <b>Manage Files</b> - View, delete files
🔍 <b>Search Files</b> - Find files easily
▶️ <b>Run Scripts</b> - Execute Python files
🛑 <b>Stop Scripts</b> - Control running code
📊 <b>View Stats</b> - Your usage statistics
⚡ <b>Speed Test</b> - Check bot response
📥 <b>Download Files</b> - Get your files
💾 <b>File Info</b> - Size, type, date details
🔗 <b>Share Files</b> - Create shareable links

━━━━━━━━━━━━━━━━━━━━
<b>✨ 100% FREE - NO LIMITS! ✨</b>
"""
    
    await message.answer(welcome_text, reply_markup=get_main_keyboard(user_id), parse_mode="HTML")

@dp.callback_query(F.data == "back_to_main")
async def callback_back_to_main(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    
    welcome_text = f"""
╔═══════════════════════╗
    🏠 <b>MAIN MENU</b> 🏠
╚═══════════════════════╝

👤 <b>User:</b> {callback.from_user.full_name}
🆔 <b>ID:</b> <code>{user_id}</code>
📦 <b>Files:</b> {len(user_files.get(user_id, []))}

<b>✨ FREE UNLIMITED STORAGE ✨</b>
"""
    await callback.message.edit_text(welcome_text, reply_markup=get_main_keyboard(user_id), parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "upload_file")
async def callback_upload_file(callback: types.CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    
    current_files = len(user_files.get(user_id, []))
    
    upload_text = f"""
╔═══════════════════════╗
    📤 <b>UPLOAD FILES</b> 📤
╚═══════════════════════╝

📊 <b>Current Files:</b> {current_files}

📝 <b>Supported Formats:</b>
🐍 Python (.py)
🟨 JavaScript (.js)
📦 ZIP Archives (.zip)
📄 Text files (.txt)
🖼️ Images (.jpg, .png)
📹 Videos (.mp4)
🎵 Audio (.mp3)
📄 Documents (.pdf, .docx)

━━━━━━━━━━━━━━━━━━━━
<b>💡 How to Upload:</b>

1️⃣ Send your file to the bot
2️⃣ Wait for upload confirmation
3️⃣ File will be saved automatically

<b>✅ NO LIMITS - COMPLETELY FREE! ✅</b>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    
    await callback.message.edit_text(upload_text, reply_markup=back_keyboard, parse_mode="HTML")
    await state.set_state(UploadStates.waiting_for_file)
    await callback.answer()

@dp.message(UploadStates.waiting_for_file, F.document)
async def handle_document_upload(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    
    if user_id in banned_users:
        await message.answer("🚫 You are banned from using this bot!")
        await state.clear()
        return
    
    document = message.document
    file_name = document.file_name
    file_ext = os.path.splitext(file_name)[1].lower()
    
    # Create user folder
    user_folder = UPLOAD_BOTS_DIR / str(user_id)
    user_folder.mkdir(exist_ok=True)
    
    # Create a temporary file for download
    with tempfile.NamedTemporaryFile(delete=False, suffix=file_ext) as temp_file:
        temp_path = temp_file.name
        
        try:
            file_size_mb = document.file_size / (1024 * 1024)
            
            status_msg = await message.answer(
                f"📤 <b>Uploading...</b>\n\n"
                f"📄 File: <code>{file_name}</code>\n"
                f"💾 Size: {file_size_mb:.2f} MB\n\n"
                f"▓░░░░░░░░░ 0%",
                parse_mode="HTML"
            )
            
            await asyncio.sleep(0.3)
            await status_msg.edit_text(
                f"📥 <b>Downloading...</b>\n\n"
                f"📄 File: <code>{file_name}</code>\n"
                f"💾 Size: {file_size_mb:.2f} MB\n\n"
                f"▓▓▓░░░░░░░ 30%",
                parse_mode="HTML"
            )
            
            # Download file to temporary location
            await bot.download(document, destination=temp_path)
            
            await status_msg.edit_text(
                f"💾 <b>Saving file...</b>\n\n"
                f"📄 File: <code>{file_name}</code>\n"
                f"💾 Size: {file_size_mb:.2f} MB\n\n"
                f"▓▓▓▓▓▓▓░░░ 70%",
                parse_mode="HTML"
            )
            
            # Move file to final location
            file_path = user_folder / file_name
            shutil.move(temp_path, file_path)
            
            if user_id not in user_files:
                user_files[user_id] = []
            
            now = datetime.now().isoformat()
            user_files[user_id].append((file_name, file_ext[1:], now, document.file_size))
            
            # Save to database
            conn = sqlite3.connect(DATABASE_PATH)
            c = conn.cursor()
            c.execute('INSERT OR REPLACE INTO user_files (user_id, file_name, file_type, upload_date, file_size) VALUES (?, ?, ?, ?, ?)',
                      (user_id, file_name, file_ext[1:], now, document.file_size))
            c.execute('UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = ?', ('total_uploads',))
            conn.commit()
            conn.close()
            
            bot_stats['total_uploads'] = bot_stats.get('total_uploads', 0) + 1
            
            await status_msg.edit_text(
                f"✅ <b>Finalizing...</b>\n\n"
                f"📄 File: <code>{file_name}</code>\n"
                f"💾 Size: {file_size_mb:.2f} MB\n\n"
                f"▓▓▓▓▓▓▓▓▓▓ 100%",
                parse_mode="HTML"
            )
            
            await asyncio.sleep(0.5)
            
            # Create keyboard based on file type
            if file_ext == '.zip':
                keyboard = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="📦 Extract ZIP", callback_data=f"extract_zip:{file_name}")],
                    [InlineKeyboardButton(text="🔗 Share File", callback_data=f"share_file:{file_name}")],
                    [InlineKeyboardButton(text="ℹ️ File Info", callback_data=f"file_info:{file_name}"),
                     InlineKeyboardButton(text="🗑️ Delete", callback_data=f"delete_file:{file_name}")],
                    [InlineKeyboardButton(text="📁 My Files", callback_data="check_files"),
                     InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
                ])
            elif file_ext == '.py':
                keyboard = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="▶️ Run Script", callback_data=f"run_script:{file_name}")],
                    [InlineKeyboardButton(text="🔗 Share File", callback_data=f"share_file:{file_name}")],
                    [InlineKeyboardButton(text="ℹ️ File Info", callback_data=f"file_info:{file_name}"),
                     InlineKeyboardButton(text="🗑️ Delete", callback_data=f"delete_file:{file_name}")],
                    [InlineKeyboardButton(text="📁 My Files", callback_data="check_files"),
                     InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
                ])
            else:
                keyboard = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="📥 Download", callback_data=f"download_file:{file_name}")],
                    [InlineKeyboardButton(text="🔗 Share File", callback_data=f"share_file:{file_name}")],
                    [InlineKeyboardButton(text="ℹ️ File Info", callback_data=f"file_info:{file_name}"),
                     InlineKeyboardButton(text="🗑️ Delete", callback_data=f"delete_file:{file_name}")],
                    [InlineKeyboardButton(text="📁 My Files", callback_data="check_files"),
                     InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
                ])
            
            await status_msg.edit_text(
                f"""
╔═══════════════════════╗
    ✅ <b>UPLOAD SUCCESS!</b> ✅
╚═══════════════════════╝

📄 <b>File:</b> <code>{file_name}</code>
📦 <b>Type:</b> {file_ext[1:].upper()}
💾 <b>Size:</b> {file_size_mb:.2f} MB
📊 <b>Total Files:</b> {len(user_files[user_id])}

🎉 File uploaded successfully!
✅ <b>FREE UNLIMITED STORAGE!</b>
""",
                reply_markup=keyboard,
                parse_mode="HTML"
            )
            
            await state.clear()
            
        except Exception as e:
            logger.error(f"Error uploading file: {e}")
            
            # Clean up temporary file if it exists
            if os.path.exists(temp_path):
                os.unlink(temp_path)
                
            await message.answer(f"❌ Upload failed: {str(e)}")
            await state.clear()

@dp.message(UploadStates.waiting_for_file)
async def handle_wrong_file_type(message: types.Message, state: FSMContext):
    await message.answer("❌ Please send a document file.")
    await state.clear()

@dp.callback_query(F.data == "check_files")
async def callback_check_files(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    files = user_files.get(user_id, [])
    
    if not files:
        text = """
╔═══════════════════════╗
    📁 <b>MY FILES</b> 📁
╚═══════════════════════╝

📭 <b>No files found!</b>

Upload your first file to get started! 🚀
"""
        back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file")],
            [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
        ])
    else:
        text = f"""
╔═══════════════════════╗
    📁 <b>MY FILES ({len(files)})</b> 📁
╚═══════════════════════╝

"""
        buttons = []
        for i, file_info in enumerate(files, 1):
            file_name, file_type, upload_date, file_size = file_info
            icon = "🐍" if file_type == "py" else "🟨" if file_type == "js" else "📦" if file_type == "zip" else "📄"
            size_str = f" ({file_size/1024/1024:.1f}MB)" if file_size else ""
            text += f"{i}. {icon} <code>{file_name}</code>{size_str}\n"
            
            buttons.append([
                InlineKeyboardButton(text=f"📥 {file_name[:15]}", callback_data=f"download_file:{file_name}"),
                InlineKeyboardButton(text=f"🔗", callback_data=f"share_file:{file_name}"),
                InlineKeyboardButton(text=f"🗑️", callback_data=f"delete_file:{file_name}")
            ])
        
        buttons.append([InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")])
        back_keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data.startswith("download_file:"))
async def callback_download_file(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_name = callback.data.split(":", 1)[1]
    
    user_folder = UPLOAD_BOTS_DIR / str(user_id)
    file_path = user_folder / file_name
    
    if not file_path.exists():
        await callback.answer("❌ File not found!", show_alert=True)
        return
    
    try:
        # Update download stats
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = ?', ('total_downloads',))
        conn.commit()
        conn.close()
        bot_stats['total_downloads'] = bot_stats.get('total_downloads', 0) + 1
        
        await callback.message.answer_document(
            FSInputFile(file_path),
            caption=f"📁 <b>Your File:</b> <code>{file_name}</code>\n\n✅ <b>FREE DOWNLOAD!</b>",
            parse_mode="HTML"
        )
        await callback.answer("✅ Download started!", show_alert=True)
        
    except Exception as e:
        logger.error(f"Error downloading file: {e}")
        await callback.answer(f"❌ Error: {str(e)}", show_alert=True)

@dp.callback_query(F.data.startswith("share_file:"))
async def callback_share_file(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_name = callback.data.split(":", 1)[1]
    
    user_folder = UPLOAD_BOTS_DIR / str(user_id)
    file_path = user_folder / file_name
    
    if not file_path.exists():
        await callback.answer("❌ File not found!", show_alert=True)
        return
    
    try:
        # Generate a unique link ID
        link_id = str(uuid.uuid4())[:8]
        
        # Store the link in database
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        now = datetime.now().isoformat()
        
        c.execute('INSERT INTO shared_links (link_id, user_id, file_name, created_date) VALUES (?, ?, ?, ?)',
                  (link_id, user_id, file_name, now))
        conn.commit()
        conn.close()
        
        # Store in memory
        shared_links[link_id] = {
            'user_id': user_id,
            'file_name': file_name,
            'created_date': now,
            'access_count': 0,
            'max_access': -1  # Unlimited access
        }
        
        # Create the shareable link
        bot_username = (await bot.get_me()).username
        share_link = f"https://t.me/{bot_username}?start=share_{link_id}"
        
        text = f"""
╔═══════════════════════╗
    🔗 <b>FILE SHARED!</b> 🔗
╚═══════════════════════╝

📄 <b>File:</b> <code>{file_name}</code>
🔗 <b>Link ID:</b> <code>{link_id}</code>
📅 <b>Expires:</b> Never
👥 <b>Access:</b> Unlimited

<b>🔗 SHAREABLE LINK:</b>
<code>{share_link}</code>

━━━━━━━━━━━━━━━━━━━━
<b>💡 How to use:</b>
1. Copy the link above
2. Share it with anyone
3. They can access your file
"""
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 Copy Link", callback_data=f"copy_link:{link_id}")],
            [InlineKeyboardButton(text="📁 My Files", callback_data="check_files"),
             InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
        ])
        
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        await callback.answer("✅ Link generated successfully!")
        
    except Exception as e:
        logger.error(f"Error sharing file: {e}")
        await callback.answer(f"❌ Error: {str(e)}", show_alert=True)

@dp.callback_query(F.data.startswith("copy_link:"))
async def callback_copy_link(callback: types.CallbackQuery):
    link_id = callback.data.split(":", 1)[1]
    
    if link_id not in shared_links:
        await callback.answer("❌ Link not found!", show_alert=True)
        return
    
    try:
        bot_username = (await bot.get_me()).username
        share_link = f"https://t.me/{bot_username}?start=share_{link_id}"
        
        await callback.answer(f"Link copied: {share_link}", show_alert=True)
    except Exception as e:
        logger.error(f"Error copying link: {e}")
        await callback.answer(f"❌ Error: {str(e)}", show_alert=True)

@dp.callback_query(F.data.startswith("file_info:"))
async def callback_file_info(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_name = callback.data.split(":", 1)[1]
    
    user_folder = UPLOAD_BOTS_DIR / str(user_id)
    file_path = user_folder / file_name
    
    if not file_path.exists():
        await callback.answer("❌ File not found!", show_alert=True)
        return
    
    file_size = file_path.stat().st_size
    file_size_mb = file_size / (1024 * 1024)
    file_ext = file_path.suffix
    modified_time = datetime.fromtimestamp(file_path.stat().st_mtime)
    
    # Check if file has shared links
    conn = sqlite3.connect(DATABASE_PATH)
    c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM shared_links WHERE user_id = ? AND file_name = ?', (user_id, file_name))
    link_count = c.fetchone()[0]
    conn.close()
    
    text = f"""
╔═══════════════════════╗
    ℹ️ <b>FILE INFO</b> ℹ️
╚═══════════════════════╝

📄 <b>Name:</b> <code>{file_name}</code>
📦 <b>Type:</b> {file_ext.upper()} File
💾 <b>Size:</b> {file_size_mb:.2f} MB
📅 <b>Modified:</b> {modified_time.strftime('%Y-%m-%d %H:%M')}
🔗 <b>Shared Links:</b> {link_count}

🔐 <b>MD5:</b> <code>{hashlib.md5(file_path.read_bytes()).hexdigest()[:16]}...</code>

✅ <b>STORED SECURELY!</b>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📥 Download", callback_data=f"download_file:{file_name}"),
         InlineKeyboardButton(text="🔗 Share", callback_data=f"share_file:{file_name}")],
        [InlineKeyboardButton(text="🗑️ Delete", callback_data=f"delete_file:{file_name}")],
        [InlineKeyboardButton(text="📁 My Files", callback_data="check_files"),
         InlineKeyboardButton(text="🏠 Home", callback_data="back_to_main")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data.startswith("delete_file:"))
async def callback_delete_file(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_name = callback.data.split(":", 1)[1]
    
    user_folder = UPLOAD_BOTS_DIR / str(user_id)
    file_path = user_folder / file_name
    
    try:
        # Stop any running scripts with this file
        script_key = f"{user_id}_{file_name}"
        if script_key in bot_scripts:
            script_info = bot_scripts[script_key]
            process = script_info['process']
            
            try:
                parent = psutil.Process(process.pid)
                children = parent.children(recursive=True)
                
                for child in children:
                    child.terminate()
                
                parent.terminate()
            except psutil.NoSuchProcess:
                pass
            
            del bot_scripts[script_key]
        
        # Delete the file
        if file_path.exists():
            file_path.unlink()
        
        # Remove from user files
        if user_id in user_files:
            user_files[user_id] = [f for f in user_files[user_id] if f[0] != file_name]
        
        # Remove from database
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('DELETE FROM user_files WHERE user_id = ? AND file_name = ?', (user_id, file_name))
        # Also remove any shared links for this file
        c.execute('DELETE FROM shared_links WHERE user_id = ? AND file_name = ?', (user_id, file_name))
        conn.commit()
        conn.close()
        
        # Remove from shared links memory
        links_to_remove = [link_id for link_id, link_data in shared_links.items() 
                          if link_data['user_id'] == user_id and link_data['file_name'] == file_name]
        for link_id in links_to_remove:
            del shared_links[link_id]
        
        await callback.answer("✅ File deleted successfully!", show_alert=True)
        await callback_check_files(callback)
        
    except Exception as e:
        logger.error(f"Error deleting file: {e}")
        await callback.answer(f"❌ Error: {str(e)}", show_alert=True)

@dp.callback_query(F.data.startswith("run_script:"))
async def callback_run_script(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_name = callback.data.split(":", 1)[1]
    
    user_folder = UPLOAD_BOTS_DIR / str(user_id)
    file_path = user_folder / file_name
    
    if not file_path.exists():
        await callback.answer("❌ File not found!", show_alert=True)
        return
    
    script_key = f"{user_id}_{file_name}"
    
    if script_key in bot_scripts:
        await callback.answer("⚠️ Script is already running!", show_alert=True)
        return
    
    file_ext = file_path.suffix.lower()
    
    if file_ext != '.py':
        await callback.answer("❌ Only Python scripts can be run!", show_alert=True)
        return
    
    try:
        log_file_path = user_folder / f"{file_path.stem}.log"
        log_file = open(log_file_path, 'w')
        
        # Set up environment for script execution
        env = os.environ.copy()
        env['PYTHONPATH'] = str(user_folder)
        
        process = subprocess.Popen(
            [sys.executable, str(file_path)],
            cwd=str(user_folder),
            stdout=log_file,
            stderr=log_file,
            env=env
        )
        
        bot_scripts[script_key] = {
            'process': process,
            'file_name': file_name,
            'user_id': user_id,
            'start_time': datetime.now(),
            'user_folder': str(user_folder),
            'log_file': log_file
        }
        
        # Update stats
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = ?', ('total_runs',))
        conn.commit()
        conn.close()
        bot_stats['total_runs'] = bot_stats.get('total_runs', 0) + 1
        
        await callback.answer(f"✅ Script started! (PID: {process.pid})", show_alert=True)
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🛑 Stop Script", callback_data=f"stop_script:{script_key}")],
            [InlineKeyboardButton(text="📁 My Files", callback_data="check_files"),
             InlineKeyboardButton(text="🏠 Home", callback_data="back_to_main")]
        ])
        
        await callback.message.edit_reply_markup(reply_markup=keyboard)
        
        # Set timeout to stop script after 5 minutes
        asyncio.create_task(script_timeout(script_key, 300))
        
    except Exception as e:
        logger.error(f"Error running script: {e}")
        await callback.answer(f"❌ Error: {str(e)}", show_alert=True)

async def script_timeout(script_key, timeout_seconds):
    """Automatically stop a script after timeout"""
    await asyncio.sleep(timeout_seconds)
    
    if script_key in bot_scripts:
        try:
            script_info = bot_scripts[script_key]
            process = script_info['process']
            log_file = script_info.get('log_file')
            
            if log_file and not log_file.closed:
                log_file.write("\n\n--- SCRIPT TERMINATED DUE TO TIMEOUT ---\n")
                log_file.close()
            
            try:
                parent = psutil.Process(process.pid)
                children = parent.children(recursive=True)
                
                for child in children:
                    child.terminate()
                
                parent.terminate()
            except psutil.NoSuchProcess:
                pass
            
            del bot_scripts[script_key]
            logger.info(f"Script {script_key} terminated due to timeout")
        except Exception as e:
            logger.error(f"Error in script timeout: {e}")

@dp.callback_query(F.data.startswith("stop_script:"))
async def callback_stop_script(callback: types.CallbackQuery):
    script_key = callback.data.split(":", 1)[1]
    
    if script_key not in bot_scripts:
        await callback.answer("❌ Script not found or already stopped!", show_alert=True)
        return
    
    try:
        script_info = bot_scripts[script_key]
        process = script_info['process']
        log_file = script_info.get('log_file')
        
        if log_file and not log_file.closed:
            log_file.write("\n\n--- SCRIPT TERMINATED BY USER ---\n")
            log_file.close()
        
        parent = psutil.Process(process.pid)
        children = parent.children(recursive=True)
        
        for child in children:
            child.terminate()
        
        parent.terminate()
        
        del bot_scripts[script_key]
        
        await callback.answer("✅ Script stopped successfully!", show_alert=True)
        await callback_back_to_main(callback)
        
    except Exception as e:
        logger.error(f"Error stopping script: {e}")
        await callback.answer(f"❌ Error: {str(e)}", show_alert=True)

@dp.callback_query(F.data.startswith("extract_zip:"))
async def callback_extract_zip(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_name = callback.data.split(":", 1)[1]
    
    user_folder = UPLOAD_BOTS_DIR / str(user_id)
    zip_path = user_folder / file_name
    
    if not zip_path.exists():
        await callback.answer("❌ ZIP file not found!", show_alert=True)
        return
    
    if not zipfile.is_zipfile(zip_path):
        await callback.answer("❌ Invalid ZIP file!", show_alert=True)
        return
    
    try:
        await callback.message.edit_text("📦 <b>Extracting ZIP file...</b>\n\nPlease wait...", parse_mode="HTML")
        
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            zip_ref.extractall(user_folder)
            all_files = zip_ref.namelist()
        
        registered_files = []
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        now = datetime.now().isoformat()
        
        for extracted_file in all_files:
            if extracted_file.endswith('/'):
                continue
            
            file_path = Path(extracted_file)
            file_ext = file_path.suffix.lower()
            
            if file_ext in ['.py', '.js', '.txt', '.jpg', '.png', '.mp4', '.mp3', '.pdf']:
                just_name = file_path.name
                
                if user_id not in user_files:
                    user_files[user_id] = []
                
                # Check if file already exists
                if not any(f[0] == just_name for f in user_files[user_id]):
                    full_path = user_folder / just_name
                    if full_path.exists():
                        file_size = full_path.stat().st_size
                        user_files[user_id].append((just_name, file_ext[1:], now, file_size))
                        
                        c.execute('INSERT OR REPLACE INTO user_files (user_id, file_name, file_type, upload_date, file_size) VALUES (?, ?, ?, ?, ?)',
                                  (user_id, just_name, file_ext[1:], now, file_size))
                        
                        registered_files.append(just_name)
        
        # Remove the ZIP file
        if user_id in user_files:
            user_files[user_id] = [f for f in user_files[user_id] if f[0] != file_name]
        
        c.execute('DELETE FROM user_files WHERE user_id = ? AND file_name = ?', (user_id, file_name))
        conn.commit()
        conn.close()
        
        if zip_path.exists():
            zip_path.unlink()
        
        registered_text = "\n".join([f"  • <code>{f}</code>" for f in registered_files[:10]])
        if len(registered_files) > 10:
            registered_text += f"\n  ... and {len(registered_files) - 10} more files"
        elif len(registered_files) == 0:
            registered_text = "  <i>No supported files found</i>"
        
        success_text = f"""
╔═══════════════════════╗
    ✅ <b>EXTRACTION SUCCESS!</b> ✅
╚═══════════════════════╝

📄 <b>ZIP File:</b> <code>{file_name}</code>
📊 <b>Total Extracted:</b> {len(all_files)} files
✅ <b>Registered:</b> {len(registered_files)} files
🗑️ <b>ZIP Deleted:</b> Automatically

<b>📋 Extracted Files:</b>
{registered_text}

📦 <b>Your Files:</b> {len(user_files.get(user_id, []))}

✨ Extraction completed successfully!
"""
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📁 My Files", callback_data="check_files"),
             InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
        ])
        
        await callback.message.edit_text(success_text, reply_markup=keyboard, parse_mode="HTML")
        await callback.answer("✅ ZIP extracted successfully!")
        
    except Exception as e:
        logger.error(f"Error extracting ZIP: {e}")
        await callback.answer(f"❌ Extraction failed: {str(e)}", show_alert=True)

@dp.callback_query(F.data == "search_files")
async def callback_search_files(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    files = user_files.get(user_id, [])
    
    text = f"""
╔═══════════════════════╗
    🔍 <b>SEARCH FILES</b> 🔍
╚═══════════════════════╝

📊 <b>Total Files:</b> {len(files)}

<b>File Types:</b>
🐍 Python: {sum(1 for f in files if f[1] == 'py')}
🟨 JavaScript: {sum(1 for f in files if f[1] == 'js')}
📦 ZIP: {sum(1 for f in files if f[1] == 'zip')}
📄 Other: {sum(1 for f in files if f[1] not in ['py', 'js', 'zip'])}

━━━━━━━━━━━━━━━━━━━━
To search, use:
<code>/search filename</code>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📁 View All Files", callback_data="check_files")],
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "bot_speed")
async def callback_bot_speed(callback: types.CallbackQuery):
    start_time = datetime.now()
    await callback.answer("⚡ Testing...")
    end_time = datetime.now()
    speed = (end_time - start_time).total_seconds() * 1000
    
    if speed < 100:
        status = "🟢 Excellent"
        emoji = "🚀"
    elif speed < 300:
        status = "🟡 Good"
        emoji = "⚡"
    else:
        status = "🔴 Slow"
        emoji = "🐌"
    
    text = f"""
╔═══════════════════════╗
    ⚡ <b>SPEED TEST</b> ⚡
╚═══════════════════════╝

{emoji} <b>Response Time:</b> {speed:.2f}ms
📊 <b>Status:</b> {status}

🖥️ <b>Server Info:</b>
• CPU: {psutil.cpu_percent()}%
• Memory: {psutil.virtual_memory().percent}%
• Uptime: Online ✅

✨ Bot is running smoothly!
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Test Again", callback_data="bot_speed"),
         InlineKeyboardButton(text="🏠 Home", callback_data="back_to_main")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")

@dp.callback_query(F.data == "statistics")
async def callback_statistics(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    
    user_file_count = len(user_files.get(user_id, []))
    
    # Calculate total file size
    total_size = 0
    if user_id in user_files:
        for file_info in user_files[user_id]:
            _, _, _, file_size = file_info
            if file_size:
                total_size += file_size
    
    # Count shared links
    conn = sqlite3.connect(DATABASE_PATH)
    c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM shared_links WHERE user_id = ?', (user_id,))
    link_count = c.fetchone()[0]
    conn.close()
    
    text = f"""
╔═══════════════════════╗
    📊 <b>YOUR STATISTICS</b> 📊
╚═══════════════════════╝

👤 <b>User:</b> {callback.from_user.full_name}
🆔 <b>ID:</b> <code>{user_id}</code>

━━━━━━━━━━━━━━━━━━━━
📦 <b>FILE STATISTICS:</b>

📁 Total Files: {user_file_count}
💾 Total Size: {total_size/1024/1024:.2f} MB
🔗 Shared Links: {link_count}
🚀 Running: {sum(1 for k in bot_scripts if k.startswith(f"{user_id}_"))}

━━━━━━━━━━━━━━━━━━━━
📈 <b>GLOBAL USAGE:</b>

📤 Total Uploads: {bot_stats.get('total_uploads', 0)}
📥 Total Downloads: {bot_stats.get('total_downloads', 0)}
▶️ Script Runs: {bot_stats.get('total_runs', 0)}

✅ <b>FREE FOREVER!</b>
"""
    
    if user_id == OWNER_ID:
        text += f"\n━━━━━━━━━━━━━━━━━━━━\n👑 <b>OWNER STATS:</b>\n"
        text += f"👥 Total Users: {len(active_users)}\n"
        text += f"📁 Total Files: {sum(len(files) for files in user_files.values())}\n"
        text += f"🔗 Total Links: {len(shared_links)}\n"
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "help_info")
async def callback_help_info(callback: types.CallbackQuery):
    text = """
╔═══════════════════════╗
    ℹ️ <b>HELP & INFO</b> ℹ️
╚═══════════════════════╝

<b>🎯 HOW TO USE:</b>

1️⃣ <b>Upload Files:</b>
   • Click 'Upload File'
   • Send any file to the bot
   • File will be saved automatically

2️⃣ <b>Run Scripts:</b>
   • Go to 'My Files'
   • Click 'Run' on Python files
   • Monitor script execution

3️⃣ <b>Manage Files:</b>
   • View all files in 'My Files'
   • Download or delete files

4️⃣ <b>Search:</b>
   • Use /search [filename]
   • Quick file lookup

5️⃣ <b>Share Files:</b>
   • Click 'Share File' on any file
   • Copy the generated link
   • Share with anyone

━━━━━━━━━━━━━━━━━━━━
<b>💡 COMMANDS:</b>

/start - Start the bot
/help - Show this help
/search - Search files
/stats - Your statistics

<b>✨ 100% FREE - NO LIMITS! ✨</b>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_panel")
async def callback_admin_panel(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    
    if user_id != OWNER_ID:
        await callback.answer("❌ Owner access required!", show_alert=True)
        return
    
    text = """
╔═══════════════════════╗
    👑 <b>OWNER PANEL</b> 👑
╚═══════════════════════╝

<b>🎛️ CONTROL CENTER:</b>

Manage users, files, and bot settings.

<b>📊 Admin Features Available!</b>

Select an option below to continue...
"""
    
    await callback.message.edit_text(text, reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")
    await callback.answer()

# Admin panel handlers
@dp.callback_query(F.data == "admin_total_users")
async def callback_admin_total_users(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    user_list = "\n".join([f"• <code>{uid}</code>" for uid in list(active_users)[:15]])
    text = f"""
╔═══════════════════════╗
    👥 <b>USER STATISTICS</b> 👥
╚═══════════════════════╝

📊 <b>Total Users:</b> {len(active_users)}
🚫 <b>Banned:</b> {len(banned_users)}
✅ <b>Active:</b> {len(active_users) - len(banned_users)}

<b>📝 Recent Users (15):</b>
{user_list}

{'...' if len(active_users) > 15 else ''}
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_total_files")
async def callback_admin_total_files(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    total_files = sum(len(files) for files in user_files.values())
    total_size = 0
    
    for files in user_files.values():
        for file_info in files:
            _, _, _, file_size = file_info
            if file_size:
                total_size += file_size
    
    text = f"""
╔═══════════════════════╗
    📁 <b>FILE STATISTICS</b> 📁
╚═══════════════════════╝

📊 <b>Total Files:</b> {total_files}
💾 <b>Total Size:</b> {total_size/1024/1024:.2f} MB
🔗 <b>Total Links:</b> {len(shared_links)}

<b>📈 Top Users:</b>
"""
    
    top_users = sorted(user_files.items(), key=lambda x: len(x[1]), reverse=True)[:5]
    for user_id, files in top_users:
        text += f"• User <code>{user_id}</code>: {len(files)} files\n"
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_running_scripts")
async def callback_admin_running_scripts(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    if not bot_scripts:
        text = """
╔═══════════════════════╗
    🚀 <b>RUNNING SCRIPTS</b> 🚀
╚═══════════════════════╝

💤 No scripts running currently
"""
        buttons = []
    else:
        text = f"""
╔═══════════════════════╗
    🚀 <b>RUNNING ({len(bot_scripts)})</b> 🚀
╚═══════════════════════╝

"""
        buttons = []
        for script_key, info in bot_scripts.items():
            runtime = (datetime.now() - info['start_time']).total_seconds()
            text += f"🔸 <code>{info['file_name']}</code>\n"
            text += f"   PID: {info['process'].pid} | User: {info['user_id']}\n"
            text += f"   Runtime: {int(runtime)}s\n\n"
            buttons.append([InlineKeyboardButton(
                text=f"🛑 Stop {info['file_name'][:15]}", 
                callback_data=f"stop_script:{script_key}"
            )])
    
    buttons.append([InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")])
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_analytics")
async def callback_admin_analytics(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    text = f"""
╔═══════════════════════╗
    📊 <b>BOT ANALYTICS</b> 📊
╚═══════════════════════╝

<b>📈 GLOBAL STATS:</b>

📤 Total Uploads: {bot_stats.get('total_uploads', 0)}
📥 Total Downloads: {bot_stats.get('total_downloads', 0)}
▶️ Script Runs: {bot_stats.get('total_runs', 0)}
👥 Total Users: {len(active_users)}
📁 Total Files: {sum(len(files) for files in user_files.values())}
🔗 Total Links: {len(shared_links)}
🚀 Running Now: {len(bot_scripts)}

<b>🛡️ SECURITY:</b>
Banned Users: {len(banned_users)}
Bot Status: ✅ Active

<b>✅ FREE FOREVER!</b>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_ban_user")
async def callback_admin_ban_user(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    text = f"""
╔═══════════════════════╗
    🚫 <b>BAN USER</b> 🚫
╚═══════════════════════╝

<b>Currently Banned:</b> {len(banned_users)} users

To ban a user, use:
<code>/ban USER_ID REASON</code>

<b>Example:</b>
<code>/ban 123456789 Spam</code>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_unban_user")
async def callback_admin_unban_user(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    text = f"""
╔═══════════════════════╗
    ✅ <b>UNBAN USER</b> ✅
╚═══════════════════════╝

<b>Banned Users:</b> {len(banned_users)}

"""
    
    if banned_users:
        text += "<b>List:</b>\n"
        for ban_id in list(banned_users)[:10]:
            text += f"🚫 <code>{ban_id}</code>\n"
    
    text += "\n<b>To unban:</b>\n<code>/unban USER_ID</code>"
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "broadcast")
async def callback_broadcast(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    text = f"""
╔═══════════════════════╗
    📢 <b>BROADCAST</b> 📢
╚═══════════════════════╝

Send a message to all users!

<b>Total Recipients:</b> {len(active_users)}

<b>Command:</b>
<code>/broadcast Your message here</code>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_clean_files")
async def callback_admin_clean_files(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    text = """
╔═══════════════════════╗
    🗑️ <b>CLEAN FILES</b> 🗑️
╚═══════════════════════╝

Clean old or unused files.

<b>Command:</b>
<code>/clean OPTION</code>

Options:
• old - Files older than 30 days
• banned - Files from banned users
• links - Expired shared links
• all - All files (DANGER!)

⚠️ This action cannot be undone!
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_backup_db")
async def callback_admin_backup_db(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    try:
        backup_path = BASE_DIR / f"backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
        
        conn = sqlite3.connect(DATABASE_PATH)
        backup_conn = sqlite3.connect(backup_path)
        conn.backup(backup_conn)
        backup_conn.close()
        conn.close()
        
        await callback.answer("✅ Database backed up!", show_alert=True)
        
        await callback.message.answer_document(
            FSInputFile(backup_path),
            caption="💾 <b>Database Backup</b>\n\nCreated: " + datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            parse_mode="HTML"
        )
        
        backup_path.unlink()
        
    except Exception as e:
        logger.error(f"Backup error: {e}")
        await callback.answer(f"❌ Backup failed: {str(e)}", show_alert=True)

@dp.callback_query(F.data == "admin_restart_bot")
async def callback_admin_restart_bot(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return
    
    text = """
╔═══════════════════════╗
    🔄 <b>RESTART BOT</b> 🔄
╚═══════════════════════╝

⚠️ <b>WARNING:</b>
This will restart the entire bot!

All running scripts will be stopped.

<b>Command:</b>
<code>/restart</code>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])
    
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

# Command handlers
@dp.message(Command("ban"))
async def cmd_ban_user(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("❌ Owner only!")
        return
    
    try:
        args = message.text.split(maxsplit=2)
        if len(args) < 2:
            await message.answer("Usage: /ban USER_ID [REASON]")
            return
        
        ban_user_id = int(args[1])
        reason = args[2] if len(args) > 2 else "No reason provided"
        
        banned_users.add(ban_user_id)
        
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('INSERT OR REPLACE INTO banned_users (user_id, banned_date, reason) VALUES (?, ?, ?)',
                  (ban_user_id, datetime.now().isoformat(), reason))
        conn.commit()
        conn.close()
        
        await message.answer(f"🚫 User <code>{ban_user_id}</code> has been banned!\n\nReason: {reason}", parse_mode="HTML")
        
    except ValueError:
        await message.answer("❌ Invalid USER_ID!")
    except Exception as e:
        logger.error(f"Error banning user: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("unban"))
async def cmd_unban_user(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("❌ Owner only!")
        return
    
    try:
        args = message.text.split()
        if len(args) != 2:
            await message.answer("Usage: /unban USER_ID")
            return
        
        unban_user_id = int(args[1])
        
        if unban_user_id not in banned_users:
            await message.answer(f"❌ User {unban_user_id} is not banned!")
            return
        
        banned_users.remove(unban_user_id)
        
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('DELETE FROM banned_users WHERE user_id = ?', (unban_user_id,))
        conn.commit()
        conn.close()
        
        await message.answer(f"✅ User <code>{unban_user_id}</code> has been unbanned!", parse_mode="HTML")
        
    except ValueError:
        await message.answer("❌ Invalid USER_ID!")
    except Exception as e:
        logger.error(f"Error unbanning user: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("broadcast"))
async def cmd_broadcast(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("❌ Owner only!")
        return
    
    try:
        broadcast_text = message.text.replace("/broadcast", "", 1).strip()
        
        if not broadcast_text:
            await message.answer("Usage: /broadcast Your message here")
            return
        
        sent_count = 0
        failed_count = 0
        
        status_msg = await message.answer(f"📢 Broadcasting to {len(active_users)} users...")
        
        for user_id in active_users:
            if user_id in banned_users:
                continue
            
            try:
                await bot.send_message(user_id, f"📢 <b>Announcement:</b>\n\n{broadcast_text}", parse_mode="HTML")
                sent_count += 1
                await asyncio.sleep(0.05)
            except Exception as e:
                logger.error(f"Failed to send to {user_id}: {e}")
                failed_count += 1
        
        await status_msg.edit_text(
            f"✅ <b>Broadcast Complete!</b>\n\n"
            f"✅ Sent: {sent_count}\n"
            f"❌ Failed: {failed_count}",
            parse_mode="HTML"
        )
        
    except Exception as e:
        logger.error(f"Error broadcasting: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("search"))
async def cmd_search_files(message: types.Message):
    user_id = message.from_user.id
    
    try:
        args = message.text.split(maxsplit=1)
        if len(args) < 2:
            await message.answer("Usage: /search filename")
            return
        
        search_term = args[1].lower()
        user_file_list = user_files.get(user_id, [])
        
        matches = []
        for file_info in user_file_list:
            file_name = file_info[0]
            if search_term in file_name.lower():
                matches.append(file_info)
        
        if not matches:
            await message.answer(f"🔍 No files found matching '<code>{search_term}</code>'", parse_mode="HTML")
            return
        
        text = f"🔍 <b>Search Results ({len(matches)}):</b>\n\n"
        
        for file_info in matches:
            file_name = file_info[0]
            file_type = file_info[1]
            icon = "🐍" if file_type == "py" else "🟨" if file_type == "js" else "📦" if file_type == "zip" else "📄"
            text += f"{icon} <code>{file_name}</code>\n"
        
        await message.answer(text, parse_mode="HTML")
        
    except Exception as e:
        logger.error(f"Search error: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    text = """
╔═══════════════════════╗
    ℹ️ <b>HELP & INFO</b> ℹ️
╚═══════════════════════╝

<b>🎯 HOW TO USE:</b>

1️⃣ <b>Upload Files:</b>
   • Click 'Upload File'
   • Send any file to the bot
   • File will be saved automatically

2️⃣ <b>Run Scripts:</b>
   • Go to 'My Files'
   • Click 'Run' on Python files
   • Monitor script execution

3️⃣ <b>Manage Files:</b>
   • View all files in 'My Files'
   • Download or delete files

4️⃣ <b>Search:</b>
   • Use /search [filename]
   • Quick file lookup

5️⃣ <b>Share Files:</b>
   • Click 'Share File' on any file
   • Copy the generated link
   • Share with anyone

━━━━━━━━━━━━━━━━━━━━
<b>💡 COMMANDS:</b>

/start - Start the bot
/help - Show this help
/search - Search files
/stats - Your statistics

<b>✨ 100% FREE - NO LIMITS! ✨</b>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    
    await message.answer(text, reply_markup=back_keyboard, parse_mode="HTML")

@dp.message(Command("stats"))
async def cmd_stats(message: types.Message):
    user_id = message.from_user.id
    user_file_count = len(user_files.get(user_id, []))
    
    # Calculate total file size
    total_size = 0
    if user_id in user_files:
        for file_info in user_files[user_id]:
            _, _, _, file_size = file_info
            if file_size:
                total_size += file_size
    
    # Count shared links
    conn = sqlite3.connect(DATABASE_PATH)
    c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM shared_links WHERE user_id = ?', (user_id,))
    link_count = c.fetchone()[0]
    conn.close()
    
    text = f"""
╔═══════════════════════╗
    📊 <b>YOUR STATISTICS</b> 📊
╚═══════════════════════╝

<b>👤 USER INFO:</b>

🆔 User ID: <code>{user_id}</code>
👤 Name: {message.from_user.full_name}
📦 Files Uploaded: {user_file_count}
💾 Total Size: {total_size/1024/1024:.2f} MB
🔗 Shared Links: {link_count}
🚀 Running: {sum(1 for k in bot_scripts if k.startswith(f"{user_id}_"))}

━━━━━━━━━━━━━━━━━━━━
📈 <b>GLOBAL USAGE:</b>

📤 Total Uploads: {bot_stats.get('total_uploads', 0)}
📥 Total Downloads: {bot_stats.get('total_downloads', 0)}
▶️ Script Runs: {bot_stats.get('total_runs', 0)}

✅ <b>FREE FOREVER!</b>
"""
    
    if user_id == OWNER_ID:
        text += f"\n━━━━━━━━━━━━━━━━━━━━\n👑 <b>OWNER STATS:</b>\n"
        text += f"👥 Total Users: {len(active_users)}\n"
        text += f"📁 Total Files: {sum(len(files) for files in user_files.values())}\n"
        text += f"🔗 Total Links: {len(shared_links)}\n"
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    
    await message.answer(text, reply_markup=back_keyboard, parse_mode="HTML")

@dp.message(Command("restart"))
async def cmd_restart(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("❌ Only the owner can restart the bot!")
        return
    
    await message.answer("🔄 Restarting bot...")
    logger.info("Bot restart initiated by owner")
    
    # Stop all running scripts
    for script_key, script_info in list(bot_scripts.items()):
        try:
            process = script_info['process']
            log_file = script_info.get('log_file')
            
            if log_file and not log_file.closed:
                log_file.write("\n\n--- SCRIPT TERMINATED DUE TO BOT RESTART ---\n")
                log_file.close()
            
            try:
                parent = psutil.Process(process.pid)
                children = parent.children(recursive=True)
                
                for child in children:
                    child.terminate()
                
                parent.terminate()
            except psutil.NoSuchProcess:
                pass
        except Exception as e:
            logger.error(f"Error stopping script {script_key}: {e}")
    
    bot_scripts.clear()
    
    # Save all data before restart
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        
        # Save bot stats
        for stat_name, stat_value in bot_stats.items():
            c.execute('UPDATE bot_stats SET stat_value = ? WHERE stat_name = ?', (stat_value, stat_name))
        
        conn.commit()
        conn.close()
        logger.info("Data saved before restart")
    except Exception as e:
        logger.error(f"Error saving data before restart: {e}")
    
    # Restart the bot
    os.execv(sys.executable, [sys.executable] + sys.argv)

@dp.message(Command("clean"))
async def cmd_clean_files(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("❌ Owner only!")
        return
    
    try:
        option = message.text.split()[1].lower() if len(message.text.split()) > 1 else None
        
        if option == "old":
            # Delete files older than 30 days
            cutoff_date = datetime.now() - timedelta(days=30)
            deleted_count = 0
            
            for user_id, files in list(user_files.items()):
                for file_info in list(files):
                    file_name, _, upload_date, _ = file_info
                    try:
                        file_date = datetime.fromisoformat(upload_date)
                        if file_date < cutoff_date:
                            # Delete file
                            file_path = UPLOAD_BOTS_DIR / str(user_id) / file_name
                            if file_path.exists():
                                file_path.unlink()
                            
                            # Remove from database
                            conn = sqlite3.connect(DATABASE_PATH)
                            c = conn.cursor()
                            c.execute('DELETE FROM user_files WHERE user_id = ? AND file_name = ?', (user_id, file_name))
                            conn.commit()
                            conn.close()
                            
                            # Remove from memory
                            files.remove(file_info)
                            deleted_count += 1
                    except (ValueError, IndexError):
                        continue
            
            await message.answer(f"✅ Deleted {deleted_count} files older than 30 days.")
            
        elif option == "banned":
            # Delete files from banned users
            deleted_count = 0
            
            for user_id in list(banned_users):
                if user_id in user_files:
                    # Delete user folder
                    user_folder = UPLOAD_BOTS_DIR / str(user_id)
                    if user_folder.exists():
                        shutil.rmtree(user_folder)
                    
                    # Remove from database
                    conn = sqlite3.connect(DATABASE_PATH)
                    c = conn.cursor()
                    c.execute('DELETE FROM user_files WHERE user_id = ?', (user_id,))
                    conn.commit()
                    conn.close()
                    
                    deleted_count += len(user_files[user_id])
                    del user_files[user_id]
            
            await message.answer(f"✅ Deleted {deleted_count} files from banned users.")
            
        elif option == "links":
            # Delete expired shared links (since we removed expiration, this will delete all links)
            deleted_count = 0
            
            conn = sqlite3.connect(DATABASE_PATH)
            c = conn.cursor()
            
            # Find all links
            c.execute('SELECT link_id FROM shared_links')
            all_links = [row[0] for row in c.fetchall()]
            
            # Delete all links from database
            c.execute('DELETE FROM shared_links')
            conn.commit()
            conn.close()
            
            # Remove from memory
            for link_id in all_links:
                if link_id in shared_links:
                    del shared_links[link_id]
                    deleted_count += 1
            
            await message.answer(f"✅ Deleted {deleted_count} shared links.")
            
        elif option == "all":
            await message.answer("❌ 'all' option is too dangerous! Use 'old', 'banned' or 'links' instead.")
            
        else:
            await message.answer("❌ Invalid option. Use: /clean [old|banned|links]")
            
    except Exception as e:
        logger.error(f"Error cleaning files: {e}")
        await message.answer(f"❌ Error: {str(e)}")

# Handle shared links in /start command
async def handle_shared_link(message: types.Message, link_id: str):
    if link_id not in shared_links:
        await message.answer("❌ This link is invalid or has been removed!")
        return
    
    link_data = shared_links[link_id]
    
    # Get file info
    user_id = link_data['user_id']
    file_name = link_data['file_name']
    
    user_folder = UPLOAD_BOTS_DIR / str(user_id)
    file_path = user_folder / file_name
    
    if not file_path.exists():
        await message.answer("❌ The file associated with this link no longer exists!")
        return
    
    # Check access count limit
    if link_data['max_access'] > 0 and link_data['access_count'] >= link_data['max_access']:
        await message.answer("❌ This link has reached its access limit!")
        return
    
    # Update access count
    shared_links[link_id]['access_count'] += 1
    conn = sqlite3.connect(DATABASE_PATH)
    c = conn.cursor()
    c.execute('UPDATE shared_links SET access_count = access_count + 1 WHERE link_id = ?', (link_id,))
    conn.commit()
    conn.close()
    
    # Send file
    try:
        file_size = file_path.stat().st_size
        file_size_mb = file_size / (1024 * 1024)
        
        await message.answer(
            f"📁 <b>Shared File:</b> <code>{file_name}</code>\n"
            f"💾 <b>Size:</b> {file_size_mb:.2f} MB\n"
            f"🔗 <b>Access Count:</b> {shared_links[link_id]['access_count']}\n\n"
            f"📥 <b>Downloading file...</b>",
            parse_mode="HTML"
        )
        
        await message.answer_document(
            FSInputFile(file_path),
            caption=f"📁 <b>File:</b> <code>{file_name}</code>\n"
                    f"💾 <b>Size:</b> {file_size_mb:.2f} MB\n"
                    f"🔗 <b>Shared via:</b> Free File Host Bot\n\n"
                    f"✅ <b>FREE DOWNLOAD!</b>",
            parse_mode="HTML"
        )
        
        # Update download stats
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = ?', ('total_downloads',))
        conn.commit()
        conn.close()
        bot_stats['total_downloads'] = bot_stats.get('total_downloads', 0) + 1
        
    except Exception as e:
        logger.error(f"Error sending shared file: {e}")
        await message.answer(f"❌ Error downloading file: {str(e)}")

async def web_server():
    app = web.Application()
    
    async def handle(request):
        return web.Response(text="🚀 Free File Host Bot - 100% FREE UNLIMITED STORAGE!")
    
    app.router.add_get('/', handle)
    
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', 5000)
    await site.start()
    logger.info("🌐 Web server started on port 5000")

async def main():
    logger.info("🚀 Starting Free File Host Bot...")
    
    # Start web server
    asyncio.create_task(web_server())
    
    # Start bot polling
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())