import discord
from discord import app_commands
from discord.ext import commands, tasks
import asyncio
from datetime import datetime, timedelta, timezone
import random
import aiohttp
import sqlite3
import sys
import io

# --- הגדרת מסד הנתונים (SQLite) ---
conn = sqlite3.connect("server_bot.db")
cursor = conn.cursor()

# עדכון מבנה הטבלה כדי שיכלול גם את מאזן המטבעות (coins) בצורה סגורה לצמיתות
cursor.execute('''CREATE TABLE IF NOT EXISTS users_stats 
                  (user_id TEXT PRIMARY KEY, msg_count INTEGER DEFAULT 0, voice_minutes INTEGER DEFAULT 0, wins_1v1 INTEGER DEFAULT 0, coins INTEGER DEFAULT 50)''')

cursor.execute('''CREATE TABLE IF NOT EXISTS marketplace 
                  (item_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, description TEXT, price INTEGER)''')

cursor.execute('''CREATE TABLE IF NOT EXISTS achievements 
                  (user_id TEXT, achievement_id TEXT, PRIMARY KEY(user_id, achievement_id))''')
conn.commit()

# --- מנגנון תיקון אוטומטי לשגיאה מ-image_43ff40.png ---
try:
    cursor.execute("SELECT coins FROM users_stats LIMIT 1;")
except sqlite3.OperationalError:
    print("[MIGRATION] העמודה coins חסרה בבסיס הנתונים. מוסיף אותה כעת...")
    cursor.execute("ALTER TABLE users_stats ADD COLUMN coins INTEGER DEFAULT 50;")
    conn.commit()

# --- הגדרות הבוט ---
intents = discord.Intents.default()
intents.message_content = True
intents.members = True 
intents.voice_states = True 
intents.presences = True  
bot = commands.Bot(command_prefix="!", intents=intents)

# --- מזהי ערוצים ותפקידים (IDs) ---
LOG_CHANNEL_ID = 1521181393860825228
WELCOME_CHANNEL_ID = 1513458197761888368
COINS_1V1_CHANNEL_ID = 1521802831689154560 
XP_CHANNEL_ID = 1521931690136698930 
TICKET_CATEGORY_ID = 1513532692908740688  

FNCS_ROLE_ID = 1521846287643840593
FNCS_ROLE_NAME = "התראות FNCS"

TOTAL_MEMBERS_VC_ID = 1522298598270701669   
ONLINE_MEMBERS_VC_ID = 1522300511326441522  

ALLOWED_INF_USERS = [1401816950060875807, 1278508835845177406]

SHOP_ITEMS = {
    "1": {"name": "V.I.P", "cost": 100, "role_name": "V.I.P"},
    "2": {"name": "Pro Player", "cost": 200, "role_name": "Pro Player"}
}

ACHIEVEMENTS_LIST = {
    "msg_100": {"name": "החפרן המתחיל", "desc": "שלח 100 הודעות צ'אט", "reward": 50, "type": "msg", "target": 100},
    "msg_1000": {"name": "מלך הצ'אט", "desc": "שלח 1,000 הודעות צ'אט", "reward": 500, "type": "msg", "target": 1000},
    "voice_60": {"name": "דברן מתחיל", "desc": "שהה שעה (60 דקות) בערוצי קול", "reward": 100, "type": "voice", "target": 60},
    "voice_600": {"name": "אגדת ה-Voice", "desc": "שהה 10 שעות (600 דקות) בערוצי קול", "reward": 1000, "type": "voice", "target": 600},
    "wins_10": {"name": "אלוף הזירה", "desc": "נצח 10 קרבות 1v1 בשרת", "reward": 300, "type": "wins", "target": 10}
}

active_matches = {}  
user_spam_counter = {}
voice_tracking = {}  
user_xp_data = {} 

current_betting_pool = {
    "active": False,
    "question": "",
    "options": {},  
    "votes": {}     
}

# --- פונקציות עזר למסד הנתונים ---

def get_db_user_stats(user_id):
    cursor.execute("SELECT msg_count, voice_minutes, wins_1v1, coins FROM users_stats WHERE user_id = ?", (str(user_id),))
    row = cursor.fetchone()
    if not row:
        cursor.execute("INSERT INTO users_stats (user_id, coins) VALUES (?, 50)", (str(user_id),))
        conn.commit()
        return 0, 0, 0, 50
    return row

def update_db_stat(user_id, column, value):
    get_db_user_stats(user_id)
    cursor.execute(f"UPDATE users_stats SET {column} = {column} + ? WHERE user_id = ?", (value, str(user_id)))
    conn.commit()

def get_user_coins(user_id):
    _, _, _, coins = get_db_user_stats(user_id)
    return coins

def update_user_coins(user_id, amount):
    get_db_user_stats(user_id)
    cursor.execute("UPDATE users_stats SET coins = coins + ? WHERE user_id = ?", (amount, str(user_id)))
    conn.commit()

def set_user_coins(user_id, amount):
    get_db_user_stats(user_id)
    cursor.execute("UPDATE users_stats SET coins = ? WHERE user_id = ?", (amount, str(user_id)))
    conn.commit()

async def check_achievements(channel_or_ctx, user_id):
    msg_count, voice_minutes, wins_1v1, coins = get_db_user_stats(user_id)
    stats = {"msg": msg_count, "voice": voice_minutes, "wins": wins_1v1}
    
    cursor.execute("SELECT achievement_id FROM achievements WHERE user_id = ?", (str(user_id),))
    unlocked = [r[0] for r in cursor.fetchall()]
    
    for ac_id, info in ACHIEVEMENTS_LIST.items():
        if ac_id not in unlocked and stats[info["type"]] >= info["target"]:
            cursor.execute("INSERT INTO achievements (user_id, achievement_id) VALUES (?, ?)", (str(user_id), ac_id))
            update_user_coins(user_id, info["reward"])
            conn.commit()
            
            embed = discord.Embed(title="🏆 הישג חדש שוחרר!", color=discord.Color.gold())
            embed.description = f"כל הכבוד ל-<@{user_id}> שפתח את ההישג:\n**{info['name']}**\n*{info['desc']}*"
            embed.add_field(name="פרס כספי שחולק", value=f"{info['reward']} מטבעות")
            await channel_or_ctx.send(embed=embed)

# --- פונקציות למשיכת נתונים מ-API חיצוני ---

async def fetch_fortnite_shop():
    url = "https://fortnite-api.com/v2/shop/br"
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=10) as response:
                if response.status == 200:
                    data = await response.json()
                    return data.get("data", {})
                return None
    except Exception as e:
        print(f"שגיאה במשיכת חנות פורטנייט: {e}")
        return None

async def fetch_fortnite_stats(epic_name: str):
    url = f"https://fortnite-api.com/v2/stats/br/v2?name={epic_name}"
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=10) as response:
                if response.status == 200:
                    res_json = await response.json()
                    return res_json.get("data", {})
                elif response.status == 404:
                    return "not_found"
                return None
    except Exception as e:
        print(f"שגיאה במשיכת סטטיסטיקות פורטנייט: {e}")
        return None

# --- ממשקי כפתורים ותפריטים (Views) ---

class VoiceLimitDropdown(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label=f"יצירת חדר עד {i} אנשים", value=str(i), emoji="🔊")
            for i in range(2, 11)
        ]
        super().__init__(placeholder="בחר את כמות האנשים המקסימלית לחדר...", options=options, custom_id="persistent_voice_limit_dropdown")
        
    async def callback(self, interaction: discord.Interaction):
        user_limit = int(self.values[0])
        guild = interaction.guild
        member = interaction.user
        category = interaction.channel.category
        channel_name = f"החדר של {member.display_name}"
        
        try:
            voice_channel = await guild.create_voice_channel(
                name=channel_name,
                category=category,
                user_limit=user_limit
            )
            await interaction.response.send_message(f"✅ חדר קולי אישי נוצר בהצלחה! {voice_channel.mention}", ephemeral=True)
            if member.voice and member.voice.channel:
                await member.move_to(voice_channel)
        except Exception as e:
            await interaction.response.send_message(f"❌ שגיאה ביצירת החדר: {e}", ephemeral=True)

class VoiceLimitView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(VoiceLimitDropdown())

class FNCSReminderView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="הוסף/הסר את תפקיד התראות FNCS", style=discord.ButtonStyle.blurple, custom_id="persistent_fncs_btn")
    async def toggle_fncs_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        role = interaction.guild.get_role(FNCS_ROLE_ID)
        if not role:
            role = discord.utils.get(interaction.guild.roles, name=FNCS_ROLE_NAME)
            
        if not role:
            await interaction.response.send_message("❌ שגיאה: רול ה-FNCS לא נמצא בשרת.", ephemeral=True)
            return

        try:
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role)
                await interaction.response.send_message("התפקיד הוסר בהצלחה. לא תקבל יותר התראות FNCS.", ephemeral=True)
            else:
                await interaction.user.add_roles(role)
                await interaction.response.send_message("התפקיד נוסף בהצלחה! תקבל התראה בכל פעם שטורניר מתחיל.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ אין לי הרשאות לנהל את הרול הזה: {e}", ephemeral=True)

class ShopDropdown(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label=f"{item['name']} | {item['cost']} מטבעות", value=key, emoji="💎")
            for key, item in SHOP_ITEMS.items()
        ]
        super().__init__(placeholder="בחר את הרול שברצונך לקנות...", options=options, custom_id="persistent_shop_dropdown")
        
    async def callback(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        user_coins = get_user_coins(user_id)
        item_id = self.values[0]
        chosen_item = SHOP_ITEMS[item_id]
        
        if user_coins < chosen_item["cost"]:
            await interaction.response.send_message(f"❌ אין לך מספיק מטבעות! עלות: {chosen_item['cost']}, ברשותך: {user_coins}.", ephemeral=True)
            return
            
        role = discord.utils.get(interaction.guild.roles, name=chosen_item["role_name"])
        if not role:
            await interaction.response.send_message(f"❌ שגיאה: הרול `{chosen_item['role_name']}` לא קיים בשרת הזה.", ephemeral=True)
            return
            
        if role in interaction.user.roles:
            await interaction.response.send_message(f"❌ אתה כבר מחזיק ברול `{chosen_item['role_name']}`!", ephemeral=True)
            return
            
        try:
            update_user_coins(user_id, -chosen_item["cost"])
            await interaction.user.add_roles(role)
            await interaction.response.send_message(f"🎉 תתחדש! הרול **{chosen_item['name']}** נקנה ונוסף לחשבונך!", ephemeral=True)
            
            log_channel = bot.get_channel(LOG_CHANNEL_ID)
            if log_channel:
                embed = discord.Embed(title="🛒 רכישה חדשה בחנות הרולים", color=discord.Color.blue())
                embed.add_field(name="הקונה", value=interaction.user.mention, inline=True)
                embed.add_field(name="הפריט", value=chosen_item["name"], inline=True)
                embed.add_field(name="מחיר עסקה", value=f"{chosen_item['cost']} מטבעות", inline=True)
                await log_channel.send(embed=embed)
        except Exception as e:
            await interaction.response.send_message(f"❌ שגיאה בהענקת הרול: {e}", ephemeral=True)

class ShopDropdownView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(ShopDropdown())

class GiveawayView(discord.ui.View):
    def __init__(self, prize_name="Giveaway", participants=None, target_count=50):
        super().__init__(timeout=None)
        self.participants = participants if participants is not None else []
        self.prize_name = prize_name
        self.target_count = target_count

    @discord.ui.button(label="היכנס להגרלה!", style=discord.ButtonStyle.green, custom_id="join_giveaway_btn_fixed")
    async def join_giveaway(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = interaction.user.id
        
        if user_id in self.participants:
            await interaction.response.send_message("❌ אתה כבר רשום להגרלה זו!", ephemeral=True)
            return

        self.participants.append(user_id)
        await interaction.response.send_message("🎉 נרשמת להגרלה בהצלחה! בהצלחה!", ephemeral=True)
        await self.update_giveaway_msg(interaction, button)

    async def update_giveaway_msg(self, interaction: discord.Interaction, button: discord.ui.Button):
        current_len = len(self.participants)
        embed = interaction.message.embeds[0]
        embed.clear_fields()
        embed.add_field(name="הפרס המוגרל:", value=f"**{self.prize_name}**", inline=False)
        embed.add_field(name="משתתפים כעת:", value=f"**{current_len}** משתמשים רשומים!", inline=False)
        
        progress_ratio = min(current_len / self.target_count, 1.0)
        progress_bar = "🟩" * int(progress_ratio * 10) + "⬛" * (10 - int(progress_ratio * 10))
        embed.add_field(name="מד התקדמות:", value=f"{progress_bar} ({current_len}/{self.target_count})", inline=False)
        
        if current_len >= self.target_count:
            winner_id = random.choice(self.participants)
            winner_member = interaction.guild.get_member(winner_id)
            
            button.disabled = True
            button.label = "ההגרלה הסתיימה!"
            button.style = discord.ButtonStyle.grey
            
            embed.title = "🎉 יש לנו זוכה מאושר בהגרלה! 🎉"
            embed.color = discord.Color.gold()
            embed.clear_fields()
            embed.add_field(name="הפרס:", value=f"**{self.prize_name}**", inline=False)
            
            if winner_member:
                embed.add_field(name="הזוכה הגדול:", value=f"{winner_member.mention}!", inline=False)
                await interaction.message.edit(embed=embed, view=self)
                await interaction.channel.send(f"🎊 כל הכבוד ל-{winner_member.mention}! זכית ב-**{self.prize_name}**! פנה לצוות לקבלת הפרס!")
            else:
                embed.add_field(name="הזוכה (מחוץ לשרת):", value=f"<@{winner_id}>", inline=False)
                await interaction.message.edit(embed=embed, view=self)
        else:
            await interaction.message.edit(embed=embed, view=self)

class ChallengeAcceptView(discord.ui.View):
    def __init__(self, challenger, challenged, bet_amount):
        super().__init__(timeout=60)
        self.challenger = challenger
        self.challenged = challenged
        self.bet_amount = bet_amount

    @discord.ui.button(label="אשר את האתגר", style=discord.ButtonStyle.green, custom_id="accept_1v1")
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.challenged.id:
            await interaction.response.send_message("❌ ההזמנה הזו לא מיועדת אליך!", ephemeral=True)
            return

        if get_user_coins(self.challenger.id) < self.bet_amount or get_user_coins(self.challenged.id) < self.bet_amount:
            await interaction.response.send_message("❌ הקרב בוטל. לאחד מהצדדים אין מספיק מטבעות זמינים כרגע.", ephemeral=False)
            self.stop()
            return

        update_user_coins(self.challenger.id, -self.bet_amount)
        update_user_coins(self.challenged.id, -self.bet_amount)

        active_matches[interaction.channel.id] = {
            "p1": self.challenger,
            "p2": self.challenged,
            "bet": self.bet_amount
        }

        embed = discord.Embed(
            title="⚔️ הקרב הגדול התחיל! ⚔️",
            description=f"משחק 1v1 בין {self.challenger.mention} ל-{self.challenged.mention} על **{self.bet_amount} מטבעות** יצא לדרך!\n\n🔹 **בסיום הקרב:** מנהל השרת ישתמש בפקודה `/win @השחקן_שניצח` כדי לחלק את הקופה.",
            color=discord.Color.red()
        )
        await interaction.response.edit_message(embed=embed, view=None)
        self.stop()

class TeamView(discord.ui.View):
    def __init__(self, owner=None, game=None, max_players=None):
        super().__init__(timeout=None)
        self.owner = owner
        self.game = game
        self.max_players = max_players
        self.members = [owner] if owner else []

    @discord.ui.button(label="להצטרפות לקבוצה לחץ כאן", style=discord.ButtonStyle.blurple, custom_id="persistent_team_join")
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.message.embeds:
            embed = interaction.message.embeds[0]
            if not self.game: self.game = embed.title.replace("חיפוש שחקנים לקבוצה | ", "") if embed.title else "משחק"
            if not self.max_players:
                for field in embed.fields:
                    if field.name == "שחקנים":
                        try: self.max_players = int(field.value.split("/")[-1].strip())
                        except: self.max_players = 4
            
            if len(self.members) <= 1:
                extracted_members = []
                cleaned_desc = embed.description.replace("!", "").replace("&", "") if embed.description else ""
                for word in cleaned_desc.split():
                    if "<@" in word and ">" in word:
                        try:
                            member_id = int(word.split("<@")[1].split(">")[0])
                            member = interaction.guild.get_member(member_id)
                            if member and member not in extracted_members: extracted_members.append(member)
                        except: continue
                if extracted_members: self.members = extracted_members

        if len(self.members) >= (self.max_players or 4):
            await interaction.response.send_message("❌ הקבוצה מלאה!", ephemeral=True)
            return

        if interaction.user not in self.members:
            self.members.append(interaction.user)
            updated_embed = discord.Embed(title=f"קבוצה נפתחה | {self.game}", color=discord.Color.dark_gray())
            updated_embed.description = f"**יוצר הקבוצה:** {self.members[0].mention}\n\n**חברי הקבוצה כרגע:**\n" + "\n".join([m.mention for m in self.members])
            updated_embed.add_field(name="משחק", value=str(self.game), inline=True)
            updated_embed.add_field(name="שחקנים", value=f"{len(self.members)} / {self.max_players}", inline=True)
            await interaction.response.edit_message(updated_embed, view=self)
        else:
            await interaction.response.send_message("❌ אתה כבר רשום בתוך הקבוצה הזו!", ephemeral=True)

class TicketControlView(discord.ui.View):
    def __init__(self): super().__init__(timeout=None)
    
    @discord.ui.button(label="קח טיפול בטיקט (Claim)", style=discord.ButtonStyle.green, custom_id="claim_button")
    async def claim_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(f"🔒 הטיקט ננעל לטיפול על ידי איש הצוות {interaction.user.mention}")
        
    @discord.ui.button(label="סגור את הפנייה", style=discord.ButtonStyle.red, custom_id="close_button")
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("⚠️ הערוץ יימחק לצמיתות בעוד כ-3 שניות...")
        await asyncio.sleep(3)
        await interaction.channel.delete()

# --- מערכת הטיקטים המעודכנת ---
class TicketDropdown(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="תמיכה כללית", description="פתיחת פנייה בנושא כללי מול צוות השרת", emoji="❓", value="general"), 
            discord.SelectOption(label="דיווח על שחקן", description="דיווח על שחקן שהפר את חוקי השרת", emoji="🚫", value="report"),
            discord.SelectOption(label="חנות ורכישת VIP", description="פתיחת פנייה בנושא רכישת תפקידים מיוחדים", emoji="👑", value="vip"),
            discord.SelectOption(label="קניית עיצוב לשרת", description="הזמנת לוגו, באנר או עיצוב קסטום לדיסקורד", emoji="🎨", value="design"),
            discord.SelectOption(label="קניית בוט בהתאמה אישית", description="פיתוח בוט מותאם אישית לפי הדרישות שלך", emoji="🤖", value="bot_dev")
        ]
        super().__init__(placeholder="בחר נושא לפתיחת פנייה...", options=options, custom_id="persistent_ticket_dropdown")
        
    async def callback(self, interaction: discord.Interaction):
        chosen_topic = self.values[0]
        guild = interaction.guild
        user = interaction.user
        
        ticket_names = {
            "general": f"ticket-כללי-{user.name}",
            "report": f"ticket-דיווח-{user.name}",
            "vip": f"ticket-וייאפי-{user.name}",
            "design": f"ticket-עיצוב-{user.name}",
            "bot_dev": f"ticket-בוט-{user.name}"
        }
        channel_name = ticket_names.get(chosen_topic, f"ticket-{user.name}")
        
        category = guild.get_channel(TICKET_CATEGORY_ID)
        
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            user: discord.PermissionOverwrite(read_messages=True, send_messages=True, attach_files=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        
        for role in guild.roles:
            if role.permissions.administrator:
                overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
            
        channel = await guild.create_text_channel(name=channel_name, category=category, overwrites=overwrites)
        
        embed = discord.Embed(title=f"🎫 פנייה חדשה בנושא: {chosen_topic}", color=discord.Color.blue())
        
        if chosen_topic == "design":
            embed.description = f"שלום {user.mention},\nפתחת פנייה עבור **קניית עיצוב לשרת** 🎨.\n\n**נא לספק את הפרטים הבאים כדי שנוכל לעזור לך:**\n1. מה סוג העיצוב שאתה צריך (לוגו, באנר, פוסטר וכו')?\n2. מה הסגנון או הצבעים שאתה מכוון אליהם?\n3. מה התקציב שלך?\n\nצוות המעצבים שלנו יתפנה אליך בהקדם!"
        elif chosen_topic == "bot_dev":
            embed.description = f"שלום {user.mention},\nפתחת פנייה עבור **קניית בוט בהתאמה אישית** 🤖.\n\n**נא לפרט בקצרה:**\n1. אילו פקודות/מערכות תרצה שיהיו בבוט שלך?\n2. האם נדרש חיבור למסד נתונים או אתר חיצוני?\n\nצוות המפתחים שלנו יתייחס לפנייתך בהקדם!"
        else:
            embed.description = f"שלום {user.mention},\nצוות השרת קיבל את פנייתך ויענה בהקדם.\nאנא פרט כאן את סיבת הפנייה ושלח קבצים במידת הצורך."
            
        await channel.send(embed=embed, view=TicketControlView())
        await interaction.response.send_message(f"✅ ערוץ הפנייה האישי שלך נוצר בהצלחה בקטגוריית הטיקטים: {channel.mention}", ephemeral=True)

class TicketDropdownView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketDropdown())

# --- מערכת האוונטים (Events) ---

@bot.event
async def on_ready():
    bot.add_view(TicketDropdownView())
    bot.add_view(TicketControlView())
    bot.add_view(TeamView()) 
    bot.add_view(GiveawayView())
    bot.add_view(ShopDropdownView())
    bot.add_view(FNCSReminderView()) 
    bot.add_view(VoiceLimitView()) 
    
    try:
        synced = await bot.tree.sync()
        print(f"[INFO] מערכת פקודות הסלאש סונכרנה בהצלחה! נטענו {len(synced)} פקודות.")
    except Exception as e:
        print(f"[ERROR] שגיאה בסנכרון פקודות הסלאש: {e}")
        
    if not voice_xp_loop.is_running(): voice_xp_loop.start()
    if not daily_fortnite_shop_loop.is_running(): daily_fortnite_shop_loop.start()
    if not server_stats_loop.is_running(): server_stats_loop.start() 
    print(f'[INFO] הבוט מחובר כעת תחת המשתמש: {bot.user}')

@bot.event
async def on_member_join(member):
    # רישום אוטומטי במסד הנתונים וחלוקת המענק
    get_db_user_stats(member.id)
        
    channel = bot.get_channel(WELCOME_CHANNEL_ID)
    if channel:
        embed = discord.Embed(
            title="👋 ברוך הבא לשרת שלנו! 👋",
            description=f"ברוך הבא לשרת הרשמי של **Smolik Server**, {member.mention}!\nשמחים מאוד שהצטרפת אלינו!",
            color=discord.Color.from_rgb(255, 215, 0),
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(name="מענק כניסה מיוחד לשרת", value="קיבלת מענק כניסה של **50 מטבעות** לחשבון השרת שלך! תוכל לבדוק פריטים לקנייה ב-`/shop`.", inline=False)
        embed.set_footer(text=f"Smolik Server | אתה חבר מספר {member.guild.member_count}!", icon_url=member.guild.icon.url if member.guild.icon else None)
        await channel.send(content=f"ברוך הבא {member.mention}", embed=embed)

@bot.event
async def on_voice_state_update(member, before, after):
    if member.bot: return

    if before.channel is not None:
        if before.channel.name.startswith("החדר של") and len(before.channel.members) == 0:
            try:
                await before.channel.delete(reason="חדר קולי ריק נמחק אוטומטית")
            except Exception as e:
                print(f"שגיאה במחיקת חדר זמני ריק: {e}")

    now = datetime.now(timezone.utc)
    if after.channel and not before.channel:
        if not after.self_mute and not after.self_deaf:
            voice_tracking[member.id] = now
    elif before.channel and (not after.channel or after.self_mute or after.self_deaf):
        if member.id in voice_tracking:
            start_time = voice_tracking.pop(member.id)
            minutes_spent = int((now - start_time).total_seconds() / 60)
            if minutes_spent > 0:
                update_db_stat(member.id, "voice_minutes", minutes_spent)
                xp_channel = bot.get_channel(XP_CHANNEL_ID)
                if xp_channel:
                    await check_achievements(xp_channel, member.id)

# --- מערכת לוגים וניטור (Logs) ---

@bot.event
async def on_message_delete(message):
    if message.author.bot: return
    log_channel = bot.get_channel(LOG_CHANNEL_ID)
    if not log_channel: return

    embed = discord.Embed(title="🗑️ הודעה נמחקה מהצ'אט", color=discord.Color.red(), timestamp=datetime.now(timezone.utc))
    embed.add_field(name="כותב ההודעה:", value=f"{message.author.mention} ({message.author.id})", inline=False)
    embed.add_field(name="ערוץ טקסט:", value=message.channel.mention, inline=False)
    embed.add_field(name="תוכן ההודעה שנמחקה:", value=message.content or "[הודעה ריקה או קובץ מדיה]", inline=False)
    embed.set_footer(text="מערכת לוגים | Smolik Server")
    await log_channel.send(embed=embed)

@bot.event
async def on_message_edit(before, after):
    if before.author.bot or before.content == after.content: return
    log_channel = bot.get_channel(LOG_CHANNEL_ID)
    if not log_channel: return

    embed = discord.Embed(title="📝 הודעה נערכה בצ'אט", color=discord.Color.orange(), timestamp=datetime.now(timezone.utc))
    embed.add_field(name="המשתמש:", value=before.author.mention, inline=False)
    embed.add_field(name="ערוץ:", value=before.channel.mention, inline=False)
    embed.add_field(name="לפני השינוי:", value=before.content or "[ריק]", inline=True)
    embed.add_field(name="אחרי השינוי:", value=after.content or "[ריק]", inline=True)
    embed.set_footer(text="מערכת לוגים | Smolik Server")
    await log_channel.send(embed=embed)

@bot.event
async def on_member_update(before, after):
    log_channel = bot.get_channel(LOG_CHANNEL_ID)
    if not log_channel: return

    if before.nick != after.nick:
        embed = discord.Embed(title="✏️ שינוי כינוי בשרת (Nickname)", color=discord.Color.blue(), timestamp=datetime.now(timezone.utc))
        embed.add_field(name="המשתמש:", value=after.mention, inline=False)
        embed.add_field(name="כינוי קודם:", value=before.nick or "ללא (כינוי דיסקורד רגיל)", inline=True)
        embed.add_field(name="כינוי חדש:", value=after.nick or "איפס את הכינוי לשם המקורי", inline=True)
        embed.set_footer(text="מערכת לוגים | Smolik Server")
        await log_channel.send(embed=embed)

    if before.timed_out_until != after.timed_out_until:
        if after.timed_out_until is not None:
            embed = discord.Embed(title="🚫 משתמש קיבל השתקה (Timeout)", color=discord.Color.dark_red(), timestamp=datetime.now(timezone.utc))
            embed.add_field(name="המשתמש המושתק:", value=after.mention, inline=False)
            embed.add_field(name="זמן סיום ההשתקה:", value=after.timed_out_until.strftime("%d/%m/%Y %H:%M"), inline=False)
            embed.set_footer(text="מערכת לוגים | Smolik Server")
            await log_channel.send(embed=embed)

# -----------------------------------------------

@bot.event
async def on_message(message):
    if message.author.bot: return
    
    user_id = message.author.id
    now = datetime.now(timezone.utc)
    
    update_db_stat(user_id, "msg_count", 1)
    await check_achievements(message.channel, user_id)
    
    if user_id not in user_xp_data:
        user_xp_data[user_id] = {"xp": 0, "level": 1, "last_msg": now - timedelta(seconds=60)}
        
    if (now - user_xp_data[user_id]["last_msg"]).seconds >= 60:
        xp_gain = random.randint(15, 25)
        user_xp_data[user_id]["xp"] += xp_gain
        user_xp_data[user_id]["last_msg"] = now
        
        current_xp = user_xp_data[user_id]["xp"]
        current_lvl = user_xp_data[user_id]["level"]
        next_lvl_xp = (current_lvl ** 2) * 150
        
        if current_xp >= next_lvl_xp:
            user_xp_data[user_id]["level"] += 1
            new_lvl = user_xp_data[user_id]["level"]
            xp_channel = bot.get_channel(XP_CHANNEL_ID)
            
            if new_lvl % 5 == 0:
                update_user_coins(user_id, 50)
                if xp_channel:
                    embed = discord.Embed(title="🎉 עלית רמה וקיבלת מענק כספי! 🎉", description=f"כל הכבוד ל-{message.author.mention}!\nהגעת ל-**רמה {new_lvl}**!\nחשבונך זוכה בפרס כספי של **50 מטבעות**!", color=discord.Color.gold())
                    await xp_channel.send(embed=embed)
            else:
                if xp_channel:
                    embed = discord.Embed(title="✨ עליית רמה!", description=f"כל הכבוד {message.author.mention}, הגעת ל-**רמה {new_lvl}**!", color=discord.Color.green())
                    await xp_channel.send(embed=embed)

    if not message.author.guild_permissions.administrator:
        if "discord.gg/" in message.content.lower() or "discord.com/invite/" in message.content.lower():
            await message.delete()
            return

        content = message.content.strip().lower()
        if user_id not in user_spam_counter: user_spam_counter[user_id] = {"last_content": content, "count": 1}
        else:
            if user_spam_counter[user_id]["last_content"] == content and content != "": user_spam_counter[user_id]["count"] += 1
            else: user_spam_counter[user_id] = {"last_content": content, "count": 1}
        
        if user_spam_counter[user_id]["count"] > 4:
            await message.delete()
            if user_spam_counter[user_id]["count"] == 5:
                try: await message.author.timeout(timedelta(minutes=5), reason="Automated Anti-Spam Mitigation")
                except: pass
            return

    await bot.process_commands(message) 

# --- לולאות ברקע (Tasks Loops) ---

@tasks.loop(minutes=10.0)
async def server_stats_loop():
    for guild in bot.guilds:
        if TOTAL_MEMBERS_VC_ID != 0:
            total_channel = guild.get_channel(TOTAL_MEMBERS_VC_ID)
            if total_channel:
                try: await total_channel.edit(name=f"📊 סה\"כ בשרת: {guild.member_count}")
                except Exception as e: print(f"שגיאה בעדכון מונה משתמשים כללי: {e}")
        
        if ONLINE_MEMBERS_VC_ID != 0:
            online_channel = guild.get_channel(ONLINE_MEMBERS_VC_ID)
            if online_channel:
                try:
                    online_count = sum(1 for m in guild.members if m.status != discord.Status.offline and not m.bot)
                    await online_channel.edit(name=f"🟢 מחוברים כעת: {online_count}")
                except Exception as e: print(f"שגיאה בעדכון מונה מחוברים: {e}")

@tasks.loop(minutes=1.0)
async def voice_xp_loop():
    for guild in bot.guilds:
        for vc in guild.voice_channels:
            if len(vc.members) >= 2:
                for member in vc.members:
                    if member.bot or member.voice.self_mute or member.voice.self_deaf: continue
                    
                    user_id = member.id
                    now = datetime.now(timezone.utc)
                    
                    if user_id not in user_xp_data:
                        user_xp_data[user_id] = {"xp": 0, "level": 1, "last_msg": now}
                        
                    user_xp_data[user_id]["xp"] += 20
                    current_xp = user_xp_data[user_id]["xp"]
                    current_lvl = user_xp_data[user_id]["level"]
                    next_lvl_xp = (current_lvl ** 2) * 150
                    
                    if current_xp >= next_lvl_xp:
                        user_xp_data[user_id]["level"] += 1
                        new_lvl = user_xp_data[user_id]["level"]
                        xp_channel = bot.get_channel(XP_CHANNEL_ID)
                        
                        if new_lvl % 5 == 0:
                            update_user_coins(user_id, 50)
                            if xp_channel:
                                embed = discord.Embed(title="🎉 עליית רמה מחברים ב-Voice! 🎉", description=f"כל הכבוד ל-{member.mention}!\nהגעת ל-**רמה {new_lvl}**!\nחשבונך זוכה בפרס כספי של **50 מטבעות**!", color=discord.Color.gold())
                                await xp_channel.send(embed=embed)
                        else:
                            if xp_channel:
                                embed = discord.Embed(title="✨ עלית רמה ב-Voice!", description=f"כל הכבוד {member.mention}, הגעת ל-**רמה {new_lvl}**!", color=discord.Color.green())
                                await xp_channel.send(embed=embed)

@tasks.loop(minutes=1.0)
async def daily_fortnite_shop_loop():
    now = datetime.now()
    if now.hour == 3 and now.minute == 0:
        shop_channel = bot.get_channel(WELCOME_CHANNEL_ID) 
        if shop_channel:
            shop_data = await fetch_fortnite_shop()
            if shop_data:
                embed = discord.Embed(title="🛒 חנות הפורטנייט היומית התעדכנה! 🛒", description="הנה הצצה לחלק מהפריטים החדשים הזמינים בחנות:", color=discord.Color.purple())
                entries = shop_data.get("entries", [])
                count = 0
                for entry in entries:
                    if count >= 6: break
                    items = entry.get("items", [])
                    bundle = entry.get("bundle", {})
                    name = "פריט מיוחד"
                    if bundle and bundle.get("name"): name = bundle.get("name")
                    elif items: name = items[0].get("name", "ללא שם")
                        
                    price = entry.get("finalPrice") or entry.get("regularPrice") or "לא ידוע"
                    embed.add_field(name=f"📦 {name}", value=f"מחיר: {price} V-Bucks", inline=True)
                    count += 1
                if count > 0: await shop_channel.send(embed=embed)
        await asyncio.sleep(60)

# --- פקודות סלאש (Slash Commands) ---

@bot.tree.command(name="achievements", description="מציג את רשימת ההישגים שפתחת בשרת")
async def achievements_slash(interaction: discord.Interaction):
    msg_count, voice_minutes, wins_1v1, coins = get_db_user_stats(interaction.user.id)
    cursor.execute("SELECT achievement_id FROM achievements WHERE user_id = ?", (str(interaction.user.id),))
    unlocked = [r[0] for r in cursor.fetchall()]
    
    embed = discord.Embed(title=f"🏆 דף ההישגים של {interaction.user.display_name}", color=discord.Color.blue())
    embed.add_field(name="הסטטיסטיקות שלך כרגע:", value=f"💬 הודעות שנשלחו: `{msg_count}`\n🎙️ זמן בחדרים קוליים: `{voice_minutes} דקות`\n⚔️ ניצחונות ב-1v1: `{wins_1v1}`", inline=False)
    
    achievements_text = ""
    for ac_id, info in ACHIEVEMENTS_LIST.items():
        status = "✅ הושלם!" if ac_id in unlocked else "🔒 נעול"
        achievements_text += f"**{info['name']}** | {status}\n*{info['desc']}* | פרס: `{info['reward']}` מטבעות\n\n"
        
    embed.add_field(name="רשימת ההישגים הכללית:", value=achievements_text, inline=False)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="shop_add", description="[מנהל] הוספת מוצר/שירות חדש לחנות השרת של המרקטפלייס")
@app_commands.checks.has_permissions(administrator=True)
async def shop_add_slash(interaction: discord.Interaction, name: str, description: str, price: int):
    cursor.execute("INSERT INTO marketplace (name, description, price) VALUES (?, ?, ?)", (name, description, price))
    conn.commit()
    await interaction.response.send_message(f"✅ המוצר **{name}** נוסף בהצלחה לחנות המרקטפלייס בעלות של {price} מטבעות!", ephemeral=True)

@bot.tree.command(name="my_shop", description="מציג את חנות השירותים המורחבת של השרת")
async def my_shop_slash(interaction: discord.Interaction):
    cursor.execute("SELECT item_id, name, description, price FROM marketplace")
    items = cursor.fetchall()
    
    if not items:
        await interaction.response.send_message("חנות המרקטפלייס ריקה כרגע. מנהלים יכולים להוסיף מוצרים עם הפקודה `/shop_add`.", ephemeral=True)
        return
        
    embed = discord.Embed(title="🏪 חנות השירותים המורחבת של השרת", description="לרכישת אחד מהשירותים, העתק והשתמש בפקודת הרכישה עם מזהה המוצר!", color=discord.Color.purple())
    for item in items:
        embed.add_field(
            name=f"🛍️ מוצר #{item[0]} | {item[1]}",
            value=f"*{item[2]}*\nמחיר: **{item[3]} מטבעות**\nפקודת קנייה: `/buy_service item_id: {item[0]}`",
            inline=False
        )
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="buy_service", description="קניית מוצר או שירות מתוך חנות המרקטפלייס של השרת")
async def buy_service_slash(interaction: discord.Interaction, item_id: int):
    user_id = interaction.user.id
    coins = get_user_coins(user_id)
    
    cursor.execute("SELECT name, price FROM marketplace WHERE item_id = ?", (item_id,))
    item = cursor.fetchone()
    
    if not item:
        await interaction.response.send_message("❌ לא נמצא פריט בחנות עם ה-ID הזה. בדוק שוב ב- `/my_shop`.", ephemeral=True)
        return
        
    item_name, item_price = item[0], item[1]
    
    if coins < item_price:
        await interaction.response.send_message(f"❌ אין לך מספיק מטבעות! עלות המוצר היא {item_price}, ובחשבונך יש {coins}.", ephemeral=True)
        return
        
    update_user_coins(user_id, -item_price)
    guild = interaction.guild
    category = guild.get_channel(TICKET_CATEGORY_ID)
    
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(read_messages=False),
        interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True, attach_files=True),
        guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
    }
    
    for role in guild.roles:
        if role.permissions.administrator:
            overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
            
    channel = await guild.create_text_channel(name=f"רכישה-{interaction.user.name}", category=category, overwrites=overwrites)
    
    embed_ticket = discord.Embed(title="📦 פנייית רכישה חדשה נפתחה!", color=discord.Color.green())
    embed_ticket.description = f"שלום לכם {interaction.user.mention}!\nרכשת בהצלחה את המוצר: **{item_name}** בעבור סכום של **{item_price}** מטבעות שירדו מחשבונך.\n\nנא להמתין. מנהל שרת יתפנה אליך כאן בקרוב כדי להעניק לך את המוצר שקנית!"
    
    await channel.send(content=f"{interaction.user.mention}", embed=embed_ticket, view=TicketControlView())
    await interaction.response.send_message(f"🎉 הרכישה בוצעה! נפתח עבורך חדר פרטי למעקב וקבלת המוצר: {channel.mention}", ephemeral=True)

@bot.tree.command(name="hello", description="הבוט יגיד לך שלום ויקבל אותך בברכה לשרת")
async def slash_hello(interaction: discord.Interaction):
    await interaction.response.send_message(f"שלום {interaction.user.mention}! ברוך הבא לשרת הרשמי שלנו **Smolik Server**! 🎉")

@bot.tree.command(name="fn_stats", description="מציג סטטיסטיקות פורטנייט מפורטות לפי שם משתמש ב-Epic")
@app_commands.describe(epic_name="שם המשתמש המדויק ב-Epic Games")
async def slash_fn_stats(interaction: discord.Interaction, epic_name: str):
    await interaction.response.defer() 
    stats = await fetch_fortnite_stats(epic_name)
    
    if stats == "not_found":
        await interaction.followup.send(f"❌ השחקן **{epic_name}** לא נמצא! ודא שהשם נכון ושפרופיל הקריירה שלך פתוח לציבור (Public).", ephemeral=True)
        return
    if not stats:
        await interaction.followup.send("❌ שגיאה בקבלת הנתונים. אנא נסה שוב מאוחר יותר או בדוק את ה-API.", ephemeral=True)
        return

    account_name = stats.get("account", {}).get("name", epic_name)
    battle_pass_lvl = stats.get("battlePass", {}).get("level", 0)
    overall = stats.get("stats", {}).get("all", {}).get("overall", {})
    wins = overall.get("wins", 0)
    kd = overall.get("kd", 0.0)
    matches = overall.get("matches", 0)
    kills = overall.get("kills", 0)
    win_rate = overall.get("winRate", 0.0)

    embed = discord.Embed(title=f"📊 סטטיסטיקות פורטנייט רשמיות | {account_name}", color=discord.Color.blue())
    embed.add_field(name="👑 רמת באטל פאס נוכחית:", value=f"Level `{battle_pass_lvl}`", inline=False)
    embed.add_field(name="🎮 משחקים ששוחקו:", value=f"{matches:,}", inline=True)
    embed.add_field(name="🏆 סך הכל ניצחונות (Wins):", value=f"{wins:,}", inline=True)
    embed.add_field(name="📈 אחוז ניצחונות כללי:", value=f"{win_rate}%", inline=True)
    embed.add_field(name="⚔️ סך הכל הריגות:", value=f"{kills:,}", inline=True)
    embed.add_field(name="💀 יחס הריגות/מיתות K/D:", value=f"`{kd:.2f}`", inline=True)
    embed.set_footer(text="Smolik Server | Fortnite Tracker System")
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="giveaway", description="יצירת הגרלה חדשה עם מד התקדמות מבוסס כמות נרשמים")
@app_commands.describe(prize="שם הפרס המוגרל", target_count="כמות האנשים שצריכים להיכנס כדי שההגרלה תיסגר אוטומטית ויבחר זוכה")
@app_commands.checks.has_permissions(administrator=True)
async def create_giveaway(interaction: discord.Interaction, prize: str, target_count: int = 50):
    embed = discord.Embed(
        title="🎁 הגרלה חדשה יצאה לדרך בשרת! 🎁", 
        description=f"לחצו על הכפתור הירוק למטה כדי להירשם ולנסות לזכות בפרס הגדול.", 
        color=discord.Color.purple()
    )
    embed.add_field(name="הפרס המוגרל:", value=f"**{prize}**", inline=False)
    embed.add_field(name="משתתפים כעת:", value="**0** משתמשים רשומים!", inline=False)
    
    progress_bar = "⬛" * 10
    embed.add_field(name="מד התקדמות:", value=f"{progress_bar} (0/{target_count})", inline=False)
    
    view = GiveawayView(prize_name=prize, participants=[], target_count=target_count)
    await interaction.response.send_message("ההגרלה נוצרה ונשלחה בהצלחה!", ephemeral=True)
    await interaction.channel.send(embed=embed, view=view)

@bot.tree.command(name="fn_shop", description="הצגת חנות הפורטנייט הנוכחית ישירות בשרת")
async def slash_fn_shop(interaction: discord.Interaction):
    await interaction.response.defer() 
    shop_data = await fetch_fortnite_shop()
    if not shop_data:
        await interaction.followup.send("❌ שגיאה: לא ניתן למשוך את נתוני החנות כרגע.", ephemeral=True)
        return
        
    embed = discord.Embed(title="🛒 חנות הפורטנייט הרשמית של היום", description="אלו הפריטים הבולטים ביותר הזמינים כעת לרכישה במשחק:", color=discord.Color.purple())
    entries = shop_data.get("entries", [])
    if not entries:
        await interaction.followup.send("החנות ריקה כרגע.", ephemeral=True)
        return

    count = 0
    for entry in entries:
        if count >= 6: break 
        items = entry.get("items", [])
        bundle = entry.get("bundle", {})
        name = "פריט במשחק"
        desc = "אין תיאור זמין"
        
        if bundle and bundle.get("name"):
            name = bundle.get("name")
            desc = bundle.get("info", "חבילת פריטים מיוחדת במחיר מוזל")
        elif items:
            name = items[0].get("name", "פריט מיוחד")
            desc = items[0].get("description", "פריט קוסמטי ייחודי לחשבון")
            
        price = entry.get("finalPrice") or entry.get("regularPrice") or "לא צוין"
        if desc and len(str(desc)) > 100: desc = str(desc)[:100] + "..."
            
        embed.add_field(name=f"📦 {name}", value=f"מחיר: {price} V-Bucks\n*{desc}*", inline=True)
        count += 1
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="level", description="בדיקת רמת ה-XP וההתקדמות הנוכחית שלך או של שחקן אחר")
async def slash_level(interaction: discord.Interaction, member: discord.Member = None):
    target = member or interaction.user
    user_id = target.id
    if user_id not in user_xp_data:
        await interaction.response.send_message(f"❌ המשתמש **{target.display_name}** עדיין לא צבר מספיק נקודות XP בשרת.", ephemeral=True)
        return
    data = user_xp_data[user_id]
    current_lvl = data["level"]
    next_lvl_xp = (current_lvl ** 2) * 150
    
    embed = discord.Embed(title=f"⭐ פרופיל הרמות של | {target.display_name}", color=discord.Color.blue())
    embed.add_field(name="רמה נוכחית בשרת:", value=f"**Level {current_lvl}**", inline=True)
    embed.add_field(name="נקודות XP לרמה הבאה:", value=f"**{data['xp']} / {next_lvl_xp} XP**", inline=True)
    embed.set_thumbnail(url=target.display_avatar.url)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="pay", description="העברת מטבעות מהחשבון האישי שלך לחשבון של משתמש אחר בשרת")
async def slash_pay(interaction: discord.Interaction, member: discord.Member, amount: int):
    sender_id = interaction.user.id
    receiver_id = member.id
    if amount <= 0 or receiver_id == sender_id:
        await interaction.response.send_message("❌ סכום ההעברה לא תקין או שניסית להעביר כסף לעצמך.", ephemeral=True)
        return
    sender_balance = get_user_coins(sender_id)
    if sender_balance < amount:
        await interaction.response.send_message("❌ אין לך מספיק מטבעות בחשבון לביצוע העברה זו!", ephemeral=True)
        return
    update_user_coins(sender_id, -amount)
    update_user_coins(receiver_id, amount)
    await interaction.response.send_message(embed=discord.Embed(title="💸 העברת כספים מוצלחת", description=f"{interaction.user.mention} העביר סכום של **{amount}** מטבעות לחשבון של {member.mention}!", color=discord.Color.green()))

@bot.tree.command(name="shop", description="פתיחת חנות הרולים הרשמית לקניית תפקידים בשרת")
async def slash_shop(interaction: discord.Interaction):
    embed = discord.Embed(title="👑 חנות הרולים הרשמית | Smolik Server", description="בחר מהתפריט למטה את התפקיד המיוחד שברצונך לקנות:\n\n👑 **V.I.P** | 100 מטבעות\n🔥 **Pro Player** | 200 מטבעות", color=discord.Color.gold())
    await interaction.response.send_message(embed=embed, view=ShopDropdownView())

@bot.tree.command(name="top", description="מציג את עשרת האנשים העשירים ביותר בשרת")
async def slash_top(interaction: discord.Interaction):
    cursor.execute("SELECT user_id, coins FROM users_stats ORDER BY coins DESC LIMIT 10")
    top_players = cursor.fetchall()
    
    if not top_players:
        await interaction.response.send_message("אין עדיין נתונים על מטבעות של משתמשים בשרת.", ephemeral=True)
        return
    description = "".join([f"**#{idx+1}** <@{p_id}> | **{c}** מטבעות\n" for idx, (p_id, c) in enumerate(top_players)])
    await interaction.response.send_message(embed=discord.Embed(title="💰 טבלת העשירים של השרת (Top 10)", description=description, color=discord.Color.blue()))

@bot.tree.command(name="coins1v1", description="הזמנת שחקן לקרב 1v1 על מטבעות שרת (בערוץ המיועד בלבד)")
async def slash_coins1v1(interaction: discord.Interaction, member: discord.Member, bet: int):
    if interaction.channel.id != COINS_1V1_CHANNEL_ID:
        await interaction.response.send_message("❌ פקודה זו ניתנת להרצה אך ורק בתוך ערוץ הטקסט הייעודי למשחקי 1v1!", ephemeral=True)
        return
    if bet < 1 or bet > 50:
        await interaction.response.send_message("❌ ניתן להמר על סכום שבין 1 ל-50 מטבעות בלבד בכל משחק!", ephemeral=True)
        return
    view = ChallengeAcceptView(interaction.user, member, bet)
    await interaction.response.send_message(content=member.mention, embed=discord.Embed(title="⚔️ אתגר 1v1 חדש נשלח! ⚔️", description=f"{member.mention}, הוזמנת לקרב 1v1 על ידי {interaction.user.mention} על קופה של **{bet}** מטבעות מכל צד!\nלחץ על האישור למטה כדי להתחיל.", color=discord.Color.orange()), view=view)

@bot.tree.command(name="win", description="[מנהל] קביעת המנצח במשחק 1v1 פעיל וחלוקת קופת המטבעות")
@app_commands.checks.has_permissions(administrator=True)
async def slash_win(interaction: discord.Interaction, winner: discord.Member):
    channel_id = interaction.channel.id
    if channel_id not in active_matches:
        await interaction.response.send_message("❌ לא נמצא משחק 1v1 פעיל שמתנהל כרגע בערוץ הטקסט הזה.", ephemeral=True)
        return
    match_data = active_matches[channel_id]
    total_prize = match_data["bet"] * 2
    update_user_coins(winner.id, total_prize)
    del active_matches[channel_id]
    
    update_db_stat(winner.id, "wins_1v1", 1)
    await check_achievements(interaction.channel, winner.id)
    
    await interaction.response.send_message(f"🏆 ברכות ל-**{winner.mention}** שניצח בקרב ה-1v1 ולקח את כל קופת המטבעות בשווי **{total_prize}** מטבעות!")

@bot.tree.command(name="team", description="יצירת פוסט חיפוש שחקנים לקבוצה עם כפתור הצטרפות")
async def slash_team(interaction: discord.Interaction, game: str, max_players: int):
    embed = discord.Embed(title=f"👥 חיפוש שחקנים לקבוצה | {game}", color=discord.Color.dark_gray())
    embed.description = f"**יוצר הקבוצה:** {interaction.user.mention}\n\n**חברי הקבוצה כרגע:**\n{interaction.user.mention}"
    embed.add_field(name="משחק", value=game, inline=True)
    embed.add_field(name="שחקנים", value=f"1 / {max_players}", inline=True)
    view = TeamView(owner=interaction.user, game=game, max_players=max_players)
    await interaction.response.send_message(embed=embed, view=view)

@bot.tree.command(name="setup_fncs", description="[מנהל] שליחת הודעה עם כפתור לקבלת תפקיד התראות ה-FNCS")
@app_commands.checks.has_permissions(administrator=True)
async def setup_fncs(interaction: discord.Interaction):
    embed = discord.Embed(title="📢 מערכת רישום להתראות טורנירי FNCS 📢", description="לחצו על הכפתור למטה כדי לקבל או להסיר את הרול של התראות FNCS ולקבל תיוג בכל פעם שטורניר מתחיל!", color=discord.Color.purple())
    await interaction.response.send_message("מערכת ה-FNCS נשלחה בהצלחה.", ephemeral=True)
    await interaction.channel.send(embed=embed, view=FNCSReminderView())

@bot.tree.command(name="fncs_alert", description="[מנהל] שליחת התראת לייב דחופה לכל מי שמחזיק ברול FNCS")
@app_commands.checks.has_permissions(administrator=True)
async def fncs_alert(interaction: discord.Interaction, details: str):
    role = interaction.guild.get_role(FNCS_ROLE_ID)
    await interaction.response.send_message("ההתראה נשלחה.", ephemeral=True)
    await interaction.channel.send(content=role.mention if role else "@FNCS Alerts", embed=discord.Embed(title="🏆 טורניר FNCS מתחיל עכשיו! 🏆", description=details, color=discord.Color.red()))

# --- פקודות קידומת רגילות (Prefix Commands - !) ---

@bot.command(name="hello")
async def hello_command(ctx):
    await ctx.send(f"שלום {ctx.author.mention}! ברוך הבא לערוץ הראשי של **Smolik Server**! 🎉")

@bot.command(name="infcoins")
async def infinite_coins_command(ctx, member: discord.Member = None):
    if ctx.author.id not in ALLOWED_INF_USERS:
        await ctx.send("❌ אין לך הרשאה להשתמש בפקודת מפתחים סודית זו!")
        return
        
    target = member or ctx.author
    set_user_coins(target.id, 999999)
    await ctx.send(f"👑 **Infinite Coins Activated!** חשבונו של {target.mention} עודכן למספר מקסימלי של (999,999) מטבעות שרת!")

@bot.command(name="sync")
@commands.has_permissions(administrator=True)
async def sync_commands_text(ctx):
    try:
        synced = await bot.tree.sync()
        await ctx.send(f"🔄 סנכרון פקודות הסלאש בוצע בהצלחה! נטענו {len(synced)} פקודות.")
    except Exception as e:
        await ctx.send(f"❌ שגיאה במהלך ביצוע הסנכרון: {e}")

@bot.command(name="setup_tickets")
@commands.has_permissions(administrator=True)
async def setup_tickets_command(ctx):
    embed = discord.Embed(title="📩 מערכת פתיחת פניות ותמיכה בשרת 📩", description="לפתיחת פנייה אישית מול מנהלי השרת, אנא בחר את הנושא המתאים ביותר מתוך תפריט הבחירה שלמטה והערוץ ייפתח מיידית.", color=discord.Color.blue())
    await ctx.message.delete()
    await ctx.send(embed=embed, view=TicketDropdownView())

@bot.command(name="setup_voice")
@commands.has_permissions(administrator=True)
async def setup_voice_command(ctx):
    embed = discord.Embed(
        title="🔊 מערכת יצירת חדרים קוליים זמניים ומגבלות",
        description="רוצה לפתוח חדר משחק פרטי משלך בשביל החברים?\nבחר מהתפריט למטה את כמות השחקנים המקסימלית הרצויה והבוט יפתח לך חדר אישי מיד!",
        color=discord.Color.blue()
    )
    await ctx.message.delete()
    await ctx.send(embed=embed, view=VoiceLimitView())

@bot.command(name="addcoins")
@commands.has_permissions(administrator=True)
async def add_coins_admin(ctx, member: discord.Member, amount: int):
    update_user_coins(member.id, amount)
    await ctx.send(f"💰 מנהל שרת העניק סכום של **{amount}** מטבעות לחשבון של המשתמש {member.mention}!")

@bot.command(name="coins")
async def check_coins(ctx, member: discord.Member = None):
    target = member or ctx.author
    await ctx.send(f"💳 מאזן המטבעות הנוכחי של **{target.display_name}** עומד על **{get_user_coins(target.id)}** מטבעות שרת.")

# --- מערכת הימורים אקטיבית על Fortnite World Cup ---

@bot.command(name="open_wc_bet")
@commands.has_permissions(administrator=True)
async def open_wc_bet_command(ctx, *, question_and_options):
    global current_betting_pool
    if current_betting_pool["active"]:
        await ctx.send("❌ ישנו הימור פעיל כרגע בשרת! עליך לסגור אותו קודם באמצעות פקודת מנהל `!close_wc_bet`.")
        return
    try:
        parts = question_and_options.split("|")
        question = parts[0].strip()
        options = {}
        for opt in parts[1:]:
            opt_num, opt_text = opt.strip().split(".", 1)
            options[int(opt_num.strip())] = opt_text.strip()
        current_betting_pool = {"active": True, "question": question, "options": options, "votes": {}}
        embed = discord.Embed(title="🏆 הימור חדש על אליפות העולם בפורטנייט נפתח! 🏆", description=f"**שאלה ופרטי ההימור:**\n❓ {question}\n\n" + "\n".join([f"**{num}**. {text}" for num, text in options.items()]), color=discord.Color.gold())
        await ctx.send(content="@everyone", embed=embed)
    except:
        await ctx.send("❌ פורמט יצירת הימור אינו תקין! מבנה דוגמה מדויק: `!open_wc_bet מי ינצח במשחק | 1. שחקן א | 2. שחקן ב`")

@bot.command(name="bet")
async def bet_command(ctx, option: int, amount: int):
    global current_betting_pool
    user_id = ctx.author.id
    if not current_betting_pool["active"] or option not in current_betting_pool["options"] or amount <= 0:
        await ctx.send("❌ מערכת ההימורים סגורה, או שבחרת באפשרות שאינה קיימת או שהזנת סכום שלילי.")
        return
    user_coins = get_user_coins(user_id)
    if user_id in current_betting_pool["votes"]: user_coins += current_betting_pool["votes"][user_id]["amount"]
    if user_coins < amount:
        await ctx.send("❌ אין לך מספיק מטבעות בחשבון על מנת להציב סכום הימור גבוה כזה!")
        return
    update_user_coins(user_id, -amount)
    current_betting_pool["votes"][user_id] = {"option": option, "amount": amount}
    await ctx.send("✅ ההימור שלך נקלט במערכת בהצלחה! בהצלחה במשחקים!")

@bot.command(name="close_wc_bet")
@commands.has_permissions(administrator=True)
async def close_wc_bet_command(ctx, winning_option: int):
    global current_betting_pool
    if not current_betting_pool["active"] or winning_option not in current_betting_pool["options"]:
        await ctx.send("❌ לא נמצא הימור פעיל, או שהמספר שהזנת אינו תואם לאף אחת מהאפשרויות שהיו קיימות.")
        return
    votes = current_betting_pool["votes"]
    total_pool = sum([vote["amount"] for vote in votes.values()])
    winning_pool = sum([vote["amount"] for vote in votes.values() if vote["option"] == winning_option])
    if winning_pool == 0:
        await ctx.send("נקבעו תוצאות! מכיוון שאף אחד לא הימר על האפשרות המנצחת, כל כספי הקופה נשארים אצל הנהלת השרת.")
        current_betting_pool["active"] = False
        return
    for u_id, vote in votes.items():
        if vote["option"] == winning_option:
            winnings = int((vote["amount"] / winning_pool) * total_pool)
            update_user_coins(int(u_id), winnings)
    await ctx.send(f"🏁 ההימור נסגר רשמית! האפשרות המנצחת היא מספר **{winning_option}**. מטבעות הזכייה חולקו לכל המנצחים בהתאם!")
    current_betting_pool["active"] = False

# --- תפיסת שגיאות הרשאות למנהלים ---
@sync_commands_text.error
@add_coins_admin.error
@setup_tickets_command.error
@setup_voice_command.error
@open_wc_bet_command.error
@close_wc_bet_command.error
@shop_add_slash.error
async def admin_errors(ctx_or_interaction, error):
    if isinstance(error, commands.MissingPermissions) or isinstance(error, app_commands.MissingPermissions):
        if isinstance(ctx_or_interaction, commands.Context):
            await ctx_or_interaction.send("❌ שגיאה: פקודה זו מיועדת אך ורק לחברי צוות הנהלה גבוהה!")
        else:
            await ctx_or_interaction.response.send_message("❌ שגיאה: פקודה זו מיועדת אך ורק לחברי צוות הנהלה גבוהה!", ephemeral=True)

# --- הרצת הבוט ותיקון הקידוד ---
if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

    # משתנה הטוקן המאובטח - החלף את הערך כאן בטוקן החדש שקיבלת מה-Discord Developer Portal
    TOKEN = 'MTUyMTExODE0NDU1MzI4NzY5MA.GsqMSx.JFUKsLPgLRH1098loh2GrqUojoSN6VDqm8SmrQ'
    
    if TOKEN == 'YOUR_NEW_TOKEN_HERE' or TOKEN == '':
        print("❌ שגיאה: אנא הכנס טוקן בוט תקין ועדכני שלקחת מתוך ה-Developer Portal של דיסקורד!")
        input("\nלחץ על Enter כדי לצאת...")
    else:
        try:
            bot.run(TOKEN)
        except discord.errors.LoginFailure:
            print("❌ שגיאה: טוקן הבוט שהזנת שגוי או פג תוקף. אנא בצע לו Reset והחלף אותו.")
            input("\nלחץ על Enter כדי לצאת...")
        except Exception as e:
            print(f"❌ שגיאה חריגה במהלך הרצת הבוט:\n{e}")
            input("\nלחץ על Enter כדי לצאת...")