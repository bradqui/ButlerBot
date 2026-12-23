---
title: AI chat and images
nav_order: 4
permalink: /ai/
---

# AI chat and images

ButlerBot chats using Anthropic's Claude and draws pictures with Google's Gemini. To see which other features use AI, and which don't, see [What uses AI]({{ '/ai-use/' | relative_url }}).

## Two ways to chat

| Command | Who sees it | Good for |
|---|---|---|
| `!ai <message>` (also `!chat`, `!ask`, `!g`) | The whole channel shares one conversation | Group questions and banter |
| `!aithread <message>` | A new thread just for that conversation | Long discussions without cluttering the channel |

**Keeping a conversation going:**
- **Reply** to any of ButlerBot's AI answers to continue that conversation.
- In an AI thread, @mention ButlerBot or reply to its messages.

**What it can do:**
- **The bot itself:** ask how to use ButlerBot, or ask it to do something, and it looks up the commands and can run them for you. See [Asking ButlerBot]({{ '/butler/' | relative_url }}); `!butler` is the same conversation as `!ai`.
- **Attachments:** it reads images, PDFs and text files you attach, or ones in the message you reply to. It also opens zips (the text files inside, like logs), and reads a long log from its end, where the latest lines are.
- **Web search:** it searches the web when it needs current information, and lists its sources under the answer.
- **Tagging people:** it can tag people it talks about. These are highlighted mentions that don't ping anyone.

**Starting fresh:**
- **Idle reset:** conversations reset after a while without activity, and when the bot restarts.
- `!ai reset` wipes the channel's (mods).

## Catching up on a busy channel

```
/catchup
```

You get a short summary of everything since you last spoke in the channel, and only you see it. The text version `!catchup` sends it to your DMs instead.

## Summarizing links

ButlerBot can read an article and sum it up in three lines (videos can't be summarized):
- **Privately:** right-click the message with the link → **Apps** → **Summarize link**. Only you see it.
- **For the channel:** click the 📄 under the link.

## Making images

Just ask in an AI chat, starting with "draw" or "image of":

```
!ai draw a castle made of cheese at sunset
!ai make it night time
```

Or use Gemini directly:

```
!draw a robot butler polishing a teacup
!draw edit add a tiny top hat
```

`!draw edit` (or "make it…" right after an image) changes the last image instead of starting over.

## Starglance help

In servers that switch it on, the AI chat is an expert on [Starglance](https://www.starglance.app), an open-source Star Citizen companion app. Ask it anything about Starglance, the same way you'd ask anything else.

- **What it reads:** Starglance's docs (the guide, FAQ and troubleshooting, changelog and hub API), its source code at the latest releases, and its GitHub issues. It answers from those rather than from memory, and links the page it used.
- **Is it a bug?** When the docs don't settle something, it reads the code for the version you run, says what it found and how sure it is, and checks whether there's already an issue for it.
- **Your logs:** attach `starglance.log` or a problem-report zip and it reads them.
- **Bugs and feature requests:** ask it to open an issue ("can you capture this request?", "open this as an issue") and it writes one up from the conversation and sends it to the team, in any channel. When it finds a likely bug nobody has reported, it offers to do the same. A bug report has your version, what happened, how to see it and the relevant log lines; a feature request keeps your own wording. Invite links, keys, hub addresses and the like are taken out. Staff review each one, and if they file it as a GitHub issue, ButlerBot tells you here with the link.
- **Help channels:** in a help forum, every post gets an answer. In a help text channel, your question gets its own thread with the answer. Either way, keep talking in that thread without @mentioning ButlerBot.
  - **Solved** (on its first answer) marks the post solved and closes it.
  - **Ask a human** pings the server's support team. After that, ButlerBot only answers there when someone @mentions it.
- Never post invite links, API keys, tokens or your hub's address. ButlerBot will ask you to delete them.

### Your org's fleet and ops

A server can be connected to its org's Starglance hub (the fleet page). Then:

- **Op cards:** each op posted on the fleet page gets a card in the server's ops channel. It shows the time, who leads, who's going and the places still open, and it updates as people sign up, when the op starts, and when it ends (with how it went). **Open on the fleet page** is where you sign up.
- **Reminders:** 30 minutes before an op, the server's ops role is pinged. When it starts, the people going are pinged.
- `!fleet` (or `/fleet`, just for you) shows who's on right now: their ship and seat, where they're heading, their mission and wing. `!ops` lists the upcoming and running ops.
- **Ask the AI:** "who's flying right now?" or "what ops are coming up this week?" work in `!ai` and `!butler`.
- **Pings find you** when you sign in to the fleet page with Discord, or when your fleet name matches your Discord name. Otherwise, `!fleet link <your fleet name>` tells ButlerBot who you are, and `!fleet unlink` undoes it.

{: .staff }
> **Connecting a hub** (admins): make an API key on the fleet page (your name → Admin → Integrations) with the **read** scope, plus **invites** if you want `!fleet invite`. Then `!starglance hub connect` opens a private form for the hub's address and the key; the key never shows in chat. `!starglance hub ops #channel` picks where op cards go, `!starglance hub role @Role` who hears about ops 30 minutes before, and `!starglance hub alerts #channel` turns on short alerts when someone's downed or loses a ship (off by default). Add `ops` to get them only while an op is running, `crew` for only the people in it, or `any` for every time: `!starglance hub alerts #channel ops`. `!starglance hub notices` opens a menu for how much of this is announced: a switch each for op cards, the 30-minute reminder, the start ping, downed and ship-lost alerts; whether op cards appear at once, a day or an hour before; whether alerts come any time, only while an op is running, or only for people in it; and quiet hours (no alerts, and new op cards wait; op reminders and starts still ping). `!fleet invite @member` DMs someone a single-use invite that lasts 7 days. `!starglance hub disconnect` forgets the key. For `/fleet`, the bot owner runs `!slash enable fleet` and `!slash sync`.

### Hosting your org's hub

Where it's offered, an org can ask for its own Starglance hub, hosted on our server, from the hosting channel:

1. Press **Request a hub** and fill in the form: your org's name, the address you'd like (`myorg` becomes `myorg.starglance.app`), roughly how many members, its RSI page if it has one, and that you agree to the hosting terms (**Read the terms** shows them). The form says at once if the address is taken or can't be used, and keeps what you typed.
2. Staff look at it. They may ask you a question by DM: press **Reply** to answer.
3. Once it's approved, the hub is made right away and ButlerBot DMs you its address and a setup link that makes you its first admin. It works once, and only until the hub restarts: if it stops working, press **Get a new link**. (With DMs closed, it comes in a private thread instead.)

Whoever asked is the person we contact about the hub, and needs to **stay in the Discord server**. If they leave, the hub is turned off after a day (its data is kept). Coming back turns it on again. If someone else in your org should take over, ask staff to change it first. When staff message you about your hub, press **Reply** to answer.

**Looking after your hub:** press **My hub** in the hosting channel, or use `!starglance myhub`, in the server or in a DM with ButlerBot (it answers by DM). It shows your hub's version and whether a newer one is out, with these buttons:

- **Restart**, if something on it is stuck. Everyone drops for a few seconds and reconnects by themselves.
- **Update**, when there's a newer release. The hub is backed up first, and is offline for up to a minute.
- **Release channel**: **Stable**, or **Beta** to get new versions early. Going back from a beta means waiting for the next Stable release.
- **Ask the staff** sends the hosting staff a message.

With more than one hub, you get a list to pick from. Only you can use these buttons, and each asks before it does anything.

{: .staff }
> **Hosting staff:** `!starglance hosting setup #desk #staff` posts the front-desk card in a read-only channel and sends requests to a staff-only channel, each as a card with **Approve**, **Ask a question** and **Deny**. **Approve** has Spaceport create the hub and sends the link; if that fails, the card says why with **Try again**. `!starglance hosting role @Role` sets who's pinged and can approve (admins always can), `!starglance hosting queue` lists what's waiting, and `!starglance hosting` shows the settings and whether Spaceport is connected. The bot owner connects Spaceport with `!set api spaceport key,<provisioning key>` (Spaceport's README, "Provisioning").

{: .staff }
> **Hosting terms** (admins): `!starglance hosting terms` opens an editor. Pick a term to edit, move or remove it, or press **Add a term**; **Preview** shows what requesters read, and **Close** takes the editor away. Changes are live as soon as you save them. By command: `!starglance hosting terms add Title: the text`, `terms edit <number> <text>`, `terms remove <number>`, `terms show`, `terms import` with a `.txt` file attached (replaces them all), and `terms reset` (the starter draft). You can also ask ButlerBot to add or change one.

{: .staff }
> **Hosted hubs** (admins): `!starglance hosting hubs` lists every hub on Spaceport, also those added there by hand, with who's responsible for each and its version. Each has a button beside it: **Manage** opens it privately, and **Remove** takes one that's gone from Spaceport off the list. `!starglance hosting hub <address, name or @member>` opens one too. A hub's card has **Message owner** (by DM; their reply comes to the staff channel), **Change owner** (or **Set owner**), **Restart**, **Update** (when there's a newer release on its channel; the hub is backed up first), **Release channel** (Stable or Beta), and **Turn off** or **Turn on** (its data is kept). Hosting staff can use the buttons too. Approved requests are added by themselves; `!starglance hosting link <address> @member` adds any other hub or changes who's responsible, and `!starglance hosting unlink <address>` forgets one. A hub you removed on Spaceport is marked **not on Spaceport any more** in the list. When an owner leaves the server, the staff channel gets the hub's card with a countdown, **Keep it on** and **Turn off now**, and the hub is turned off a day later. `!starglance hosting leaving 2 days` changes that (`now` for at once, `off` for never). Restarting, updating and channels need Spaceport 0.11.0 or newer. ButlerBot can't touch a hub added by hand on Spaceport until you let it, on Spaceport's page: the hub's **Settings → Let the bot manage it**.

{: .staff }
> **Issue reports** (admins): `!starglance issues #channel` sends the AI's bug reports and feature requests to a staff channel (and turns the feature on; leave the channel out to turn it off). Each is a card with **File it** (opens a public GitHub issue: a bug in the bug form's layout, labelled `bug`, or a feature request labelled `enhancement`), **Edit** (title, the description, steps or why, version, channel and patch) and **Reject** (with an optional reason the reporter is told). The support role is pinged for each, and support staff (that role, Manage Threads, or mods) handle them. A person can send three a day (`!starglance issues limit <number>` changes it, 0 for no limit); support staff aren't limited. Filing needs a GitHub token with **Issues: write** on the Starglance repo: the bot owner sets it with `!set api github token,<token>`.

{: .staff }
> **Setting it up** (admins, `!starglance`): `!starglance support add #help` makes a forum or text channel a help channel (and turns Starglance knowledge on), `!starglance support role @Support` sets who **Ask a human** pings, and `!starglance ai on|off` switches the knowledge itself. In a forum, a tag called **Solved** is added when a post is solved. ButlerBot needs Send Messages in Threads (and Create Public Threads for a text channel). It checks GitHub hourly for new Starglance releases.

## Limits and costs

- AI use costs real money, so admins may set a **daily limit** per person (`!claude limit`).
  - Mods and admins aren't limited.
  - Questions about using the bot don't count. Questions about Starglance do.
  - When you hit it, ButlerBot says so; it resets at midnight UTC.
- `!claude usage` sends your own usage and estimated cost to your DMs, and puts a ✅ on your command. If your DMs are closed, it's posted in the channel instead.

## Personality

ButlerBot comes with its own personality: a slightly put-upon robot butler who runs "the Manor." It applies everywhere the bot uses AI, and a server's admins can replace or adjust it.

{: .staff }
> **Admin settings** (`!claude …`):
> - `persona [text]` and `defaultpersona [text|current|clear]` set the personality. You can attach a `.txt` file for long ones (up to 8,000 characters). `persona reset` goes back to the server's saved default, or to ButlerBot's own when there isn't one.
> - `websearch on|off`
> - `limit <per day>`
> - `usage [member]`: the server's totals and every member's usage, or one member's usage, shown where you ask
> - `resetusage`
>
> **Mods:** `!claude channelmodel <model|reset>` picks the model for a channel and its threads. `sonnet`, `opus` and `haiku` always mean the newest of each, so a channel set to `sonnet` moves to a new Sonnet by itself; `sonnet 5.5` stays on that one. `!claude models` lists what can be picked, read from Anthropic's own list, so a new release shows up without a bot update (its price is assumed to match the one before until the bot's table knows it).
>
> **Gemini:** `!gemini channelmodel` sets a channel's image model; see `!gemini list` and `!gemini settings`. Use `image`, `3image` or a name from `!gemini list`; other names are turned down.
>
> The bot owner sets the default model, effort and memory length, and the API keys.
