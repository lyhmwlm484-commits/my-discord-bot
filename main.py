const {
  Client,
  GatewayIntentBits,
  Partials,
  EmbedBuilder,
  ActionRowBuilder,
  ButtonBuilder,
  ButtonStyle,
  ChannelType,
  PermissionFlagsBits,
  REST,
  Routes,
  SlashCommandBuilder
} = require('discord.js');

const client = new Client({
  intents: [
    GatewayIntentBits.Guilds,
    GatewayIntentBits.GuildMembers,      // לזיהוי כניסת משתמשים
    GatewayIntentBits.GuildVoiceStates,  // להגרלות בחדרי קול
    GatewayIntentBits.GuildMessages
  ],
  partials: [Partials.Channel]
});

// הגדרות מערכת - שנה לפי ה-ID בשרת שלך
const CONFIG = {
  TOKEN: 'YOUR_BOT_TOKEN',
  CLIENT_ID: 'YOUR_BOT_CLIENT_ID',
  GUILD_ID: 'YOUR_SERVER_ID',
  LOG_CHANNEL_ID: '123456789012345678', // חדר הלוגים
  TICKET_CATEGORY_ID: null,              // ID של קטגוריה לטיקטים (או null)
  STAFF_ROLE_ID: '123456789012345678'    // רול של צוות התמיכה
};

// ---------------------- 1. רישום פקודות סלאש ----------------------
const commands = [
  new SlashCommandBuilder()
    .setName('setup-tickets')
    .setDescription('שולח פאנל לפתיחת טיקטים בחדר הנוכחי')
    .setDefaultMemberPermissions(PermissionFlagsBits.Administrator),

  new SlashCommandBuilder()
    .setName('giveaway')
    .setDescription('הגרלה בין כל המשתמשים בחדר הקולי')
    .setDefaultMemberPermissions(PermissionFlagsBits.ManageGuild)
    .addStringOption(opt => opt.setName('prize').setDescription('מה הפרס?').setRequired(false))
].map(cmd => cmd.toJSON());

client.once('ready', async () => {
  console.log(`✅ מחובר בתור ${client.user.tag}`);

  const rest = new REST({ version: '10' }).setToken(CONFIG.TOKEN);
  try {
    await rest.put(
      Routes.applicationGuildCommands(CONFIG.CLIENT_ID, CONFIG.GUILD_ID),
      { body: commands }
    );
    console.log('⚡ פקודות סלאש נטענו בהצלחה.');
  } catch (error) {
    console.error('שגיאה ברישום פקודות:', error);
  }
});

// ---------------------- 2. מערכת Welcome בפרטי ----------------------
client.on('guildMemberAdd', async (member) => {
  if (member.user.bot) return;

  const welcomeEmbed = new EmbedBuilder()
    .setColor('#5865F2')
    .setTitle(`✨ ברוך הבא לשרת ${member.guild.name}! ✨`)
    .setThumbnail(member.user.displayAvatarURL({ dynamic: true }))
    .setDescription(`היי ${member}, שמחים שהצטרפת אלינו! 🎉\nמוזמן לפתוח טיקט אם אתה צריך עזרה או שירות.`)
    .setFooter({ text: `חבר שרת מס׳ #${member.guild.memberCount}` })
    .setTimestamp();

  try {
    await member.send({ embeds: [welcomeEmbed] });
  } catch {
    console.log(`לא ניתן לשלוח הודעה פרטית ל-${member.user.tag}`);
  }
});

// ---------------------- 3. ניהול פקודות ואינטראקציות ----------------------
client.on('interactionCreate', async (interaction) => {
  // פקודות סלאש
  if (interaction.isChatInputCommand()) {
    if (interaction.commandName === 'setup-tickets') {
      const panelEmbed = new EmbedBuilder()
        .setColor('#2B2D31')
        .setTitle('📩 מערכת פניות ותמיכה')
        .setDescription('בחר באפשרות המתאימה מטה לפתיחת פנייה מול הצוות:')
        .setFooter({ text: interaction.guild.name });

      const row = new ActionRowBuilder().addComponents(
        new ButtonBuilder()
          .setCustomId('ticket_tweaks')
          .setLabel('קניית טוויקים')
          .setEmoji('⚡')
          .setStyle(ButtonStyle.Success),
        new ButtonBuilder()
          .setCustomId('ticket_general')
          .setLabel('תמיכה כללית')
          .setEmoji('📩')
          .setStyle(ButtonStyle.Secondary)
      );

      await interaction.reply({ content: '✅ פאנל הטיקטים נשלח בהצלחה.', ephemeral: true });
      return interaction.channel.send({ embeds: [panelEmbed], components: [row] });
    }

    if (interaction.commandName === 'giveaway') {
      const voiceChannel = interaction.member.voice.channel;
      const prize = interaction.options.getString('prize') || 'פרס מיוחד';

      if (!voiceChannel) {
        return interaction.reply({ content: '❌ עליך להיות בתוך חדר קולי כדי להריץ את ההגרלה.', ephemeral: true });
      }

      const members = voiceChannel.members.filter(m => !m.user.bot);
      if (members.size === 0) {
        return interaction.reply({ content: '❌ אין משתמשים אמיתיים בחדר הקולי.', ephemeral: true });
      }

      const winner = members.random();
      const gwEmbed = new EmbedBuilder()
        .setColor('#FEE75C')
        .setTitle('🎉 זוכה בהגרלה הקולית!')
        .setDescription(`🏆 **הזוכה:** ${winner}\n🎁 **הפרס:** ${prize}\n🔊 **חדר:** ${voiceChannel.name}`)
        .setFooter({ text: `מתוך ${members.size} משתמשים בחדר` })
        .setTimestamp();

      return interaction.reply({ content: `🎉 מזל טוב ${winner}!`, embeds: [gwEmbed] });
    }
  }

  // לחיצות על כפתורים (פתיחה וסגירת טיקטים)
  if (interaction.isButton()) {
    const logChannel = interaction.guild.channels.cache.get(CONFIG.LOG_CHANNEL_ID);

    // פתיחת טיקט
    if (interaction.customId === 'ticket_tweaks' || interaction.customId === 'ticket_general') {
      const isTweaks = interaction.customId === 'ticket_tweaks';
      const channelName = `${isTweaks ? 'tweaks' : 'ticket'}-${interaction.user.username}`;

      // בדיקה אם למשתמש כבר יש טיקט פתוח
      const existing = interaction.guild.channels.cache.find(c => c.name === channelName.toLowerCase());
      if (existing) {
        return interaction.reply({ content: `❌ כבר יש לך טיקט פתוח: ${existing}`, ephemeral: true });
      }

      await interaction.deferReply({ ephemeral: true });

      const channel = await interaction.guild.channels.create({
        name: channelName,
        type: ChannelType.GuildText,
        parent: CONFIG.TICKET_CATEGORY_ID || null,
        permissionOverwrites: [
          {
            id: interaction.guild.id,
            deny: [PermissionFlagsBits.ViewChannel]
          },
          {
            id: interaction.user.id,
            allow: [PermissionFlagsBits.ViewChannel, PermissionFlagsBits.SendMessages, PermissionFlagsBits.AttachFiles]
          },
          {
            id: CONFIG.STAFF_ROLE_ID,
            allow: [PermissionFlagsBits.ViewChannel, PermissionFlagsBits.SendMessages, PermissionFlagsBits.AttachFiles]
          }
        ]
      });

      const closeRow = new ActionRowBuilder().addComponents(
        new ButtonBuilder()
          .setCustomId('ticket_close')
          .setLabel('סגור טיקט')
          .setEmoji('🔒')
          .setStyle(ButtonStyle.Danger)
      );

      // הודעה בתוך הטיקט בהתאם לסוג
      let welcomeMsg = '';
      if (isTweaks) {
        welcomeMsg = `היי ${interaction.user}, תודה שפנית לקניית טוויקים!\n**עוד כמה שניות חבר צוות יענה לך.** בינתיים, פרט איזה מחשב יש לך ואיזה טוויקים אתה מחפש.`;
      } else {
        welcomeMsg = `היי ${interaction.user}, תודה שפנית לתמיכה! פרט את בקשתך ונציג יתפנה אליך בהקדם.`;
      }

      const ticketEmbed = new EmbedBuilder()
        .setColor(isTweaks ? '#57F287' : '#5865F2')
        .setTitle(isTweaks ? '⚡ טיקט קניית טוויקים' : '📩 טיקט תמיכה')
        .setDescription(welcomeMsg)
        .setTimestamp();

      await channel.send({ content: `${interaction.user} | <@&${CONFIG.STAFF_ROLE_ID}>`, embeds: [ticketEmbed], components: [closeRow] });
      await interaction.editReply({ content: `✅ הטיקט שלך נפתח בהצלחה: ${channel}` });

      // לוג פתיחת טיקט
      if (logChannel) {
        const logEmbed = new EmbedBuilder()
          .setColor('#57F287')
          .setTitle('📝 לוג טיקט: נפתח טיקט חדש')
          .addFields(
            { name: 'משתמש', value: `${interaction.user.tag} (${interaction.user.id})`, inline: true },
            { name: 'סוג טיקט', value: isTweaks ? 'קניית טוויקים' : 'תמיכה כללית', inline: true },
            { name: 'ערוץ', value: `${channel.name}`, inline: false }
          )
          .setTimestamp();
        logChannel.send({ embeds: [logEmbed] });
      }
    }

    // סגירת טיקט
    if (interaction.customId === 'ticket_close') {
      await interaction.reply('🔒 הטיקט ייסגר ויימחק בעוד 5 שניות...');

      if (logChannel) {
        const logEmbed = new EmbedBuilder()
          .setColor('#ED4245')
          .setTitle('🗑️ לוג טיקט: טיקט נסגר')
          .addFields(
            { name: 'נסגר על ידי', value: `${interaction.user.tag}`, inline: true },
            { name: 'שם הערוץ', value: `${interaction.channel.name}`, inline: true }
          )
          .setTimestamp();
        await logChannel.send({ embeds: [logEmbed] });
      }

      setTimeout(() => {
        interaction.channel.delete().catch(() => {});
      }, 5000);
    }
  }
});

client.login(MTUyMTExODE0NDU1MzI4NzY5MA.GD5El9.V05WvNLH6LkK0MDNvC4LyT8AwSi7iK1feV1VTA);
