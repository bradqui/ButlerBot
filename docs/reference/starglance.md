---
title: Starglance
parent: Command reference
nav_order: 27
permalink: /reference/starglance/
---

# Starglance

Starglance help: the AI knows Starglance's docs and code, and help channels get answers.

For a task-by-task guide, see [AI chat and images]({{ '/ai/' | relative_url }}).

{% raw %}
<a id="fleet"></a>
### !fleet

`!fleet`

**Who:** everyone

Who's on in your org's Starglance fleet right now.

<a id="fleet-invite"></a>
### !fleet invite

`!fleet invite [member]`

**Who:** admins, or anyone with the manage guild permission

DM someone (or yourself) a single-use invite to the fleet, good for 7 days.

<a id="fleet-link"></a>
### !fleet link

`!fleet link <member>`

**Who:** everyone

Tell the bot which fleet member you are, so op pings and cards find you. Give your name on the fleet page,
or your member id (the part after #m= when you open yourself there). Signing in to the fleet page with
Discord usually does this for you.

<a id="fleet-unlink"></a>
### !fleet unlink

`!fleet unlink`

**Who:** everyone

Forget which fleet member you said you are.

<a id="ops"></a>
### !ops

`!ops`

**Who:** everyone

Your org's upcoming and running Starglance ops, with links to sign up.

<a id="starglance"></a>
### !starglance

`!starglance`

**Who:** everyone · **Also:** `!sg`

Starglance: your own hosted hub (`!starglance myhub`), and for admins everything about Starglance here.

<a id="starglance-ai"></a>
### !starglance ai

`!starglance ai <enabled>`

**Who:** admins, or anyone with the manage guild permission

Turn the AI's Starglance knowledge (docs, code and GitHub issues) on or off in this server.

<a id="starglance-hosting"></a>
### !starglance hosting

`!starglance hosting`

**Who:** admins, or anyone with the manage guild permission

Hosting requests: orgs ask for a Starglance hub, staff approve, and Spaceport creates it.

<a id="starglance-hosting-hub"></a>
### !starglance hosting hub

`!starglance hosting hub <which>`

**Who:** admins, or anyone with the manage guild permission

One hosted hub, by its address, name or owner: message or change the owner, restart or update it, pick its
release channel, or turn it off or on. One that was removed on Spaceport can be removed from the list.

<a id="starglance-hosting-hubs"></a>
### !starglance hosting hubs

`!starglance hosting hubs`

**Who:** admins, or anyone with the manage guild permission

Every hub on Spaceport and who's responsible for it, each with a button: Manage, or Remove for one that's
gone from Spaceport.

<a id="starglance-hosting-leaving"></a>
### !starglance hosting leaving

`!starglance hosting leaving <when>`

**Who:** admins, or anyone with the manage guild permission

What happens to a hub when the person responsible for it leaves this server: `24h` or `2 days` turns it off
that long after, `now` at once, and `off` never (staff are told either way). Its data is always kept.

<a id="starglance-hosting-link"></a>
### !starglance hosting link

`!starglance hosting link <address> <member>`

**Who:** admins, or anyone with the manage guild permission

Set who's responsible for a hosted hub. Also adds a hub that wasn't requested here.

<a id="starglance-hosting-queue"></a>
### !starglance hosting queue

`!starglance hosting queue`

**Who:** admins, or anyone with the manage guild permission

Hosting requests still waiting, with links to their cards.

<a id="starglance-hosting-role"></a>
### !starglance hosting role

`!starglance hosting role [role]`

**Who:** admins, or anyone with the manage guild permission

Who handles hosting requests: pinged for each one, and can approve (admins always can).

<a id="starglance-hosting-setup"></a>
### !starglance hosting setup

`!starglance hosting setup <desk> <staff>`

**Who:** admins, or anyone with the manage guild permission

Post the front-desk card (Request a hub, Read the terms) in `desk`, and send requests to `staff` (a channel
only staff can see). Make the desk read-only for members so the card stays on top.

<a id="starglance-hosting-terms"></a>
### !starglance hosting terms

`!starglance hosting terms`

**Who:** admins, or anyone with the manage guild permission

Edit the hosting terms in a menu: add, change, move or remove one term at a time.

<a id="starglance-hosting-terms-add"></a>
### !starglance hosting terms add

`!starglance hosting terms add <text>`

**Who:** admins, or anyone with the manage guild permission

Add a term at the end. Start with a title and a colon if you like: `Backups: We keep them for 14 days.`

<a id="starglance-hosting-terms-edit"></a>
### !starglance hosting terms edit

`!starglance hosting terms edit <number> <text>`

**Who:** admins, or anyone with the manage guild permission

Replace one term's text, by its number. It keeps its title unless you give a new one: `Title: the text`.

<a id="starglance-hosting-terms-import"></a>
### !starglance hosting terms import

`!starglance hosting terms import`

**Who:** admins, or anyone with the manage guild permission

Replace all the terms with an attached .txt or .md file: numbered terms, or one per paragraph.

<a id="starglance-hosting-terms-remove"></a>
### !starglance hosting terms remove

`!starglance hosting terms remove <number>`

**Who:** admins, or anyone with the manage guild permission

Remove one term, by its number.

<a id="starglance-hosting-terms-reset"></a>
### !starglance hosting terms reset

`!starglance hosting terms reset`

**Who:** admins, or anyone with the manage guild permission

Go back to the starter draft. Your own terms are gone then.

<a id="starglance-hosting-terms-show"></a>
### !starglance hosting terms show

`!starglance hosting terms show`

**Who:** admins, or anyone with the manage guild permission

Show the hosting terms the way requesters read them.

<a id="starglance-hosting-unlink"></a>
### !starglance hosting unlink

`!starglance hosting unlink <address>`

**Who:** admins, or anyone with the manage guild permission

Stop keeping track of a hub, for one that was removed on Spaceport. The hub itself isn't touched.

<a id="starglance-hub"></a>
### !starglance hub

`!starglance hub`

**Who:** admins, or anyone with the manage guild permission

Connect this server to your org's Starglance hub: op cards, reminders, `!fleet` and fleet alerts.

<a id="starglance-hub-alerts"></a>
### !starglance hub alerts

`!starglance hub alerts [channel] [when]`

**Who:** admins, or anyone with the manage guild permission

Where fleet alerts go (someone downed, or a ship lost), and when: `any` time, only while an op is running
(`ops`), or only for the people in it (`crew`). Leave both out to turn alerts off.

<a id="starglance-hub-connect"></a>
### !starglance hub connect

`!starglance hub connect`

**Who:** admins, or anyone with the manage guild permission

Connect a hub: opens a private form for its address and an API key (the key never shows in chat).

<a id="starglance-hub-disconnect"></a>
### !starglance hub disconnect

`!starglance hub disconnect`

**Who:** admins, or anyone with the manage guild permission

Disconnect the hub and forget its API key.

<a id="starglance-hub-notices"></a>
### !starglance hub notices

`!starglance hub notices`

**Who:** admins, or anyone with the manage guild permission · **Also:** `!starglance hub notify`

Choose what's announced from the fleet, and when: a switch for op cards, the 30-minute reminder, the start
ping, downed and ship-lost alerts; how early op cards appear; alerts only during ops; and quiet hours.

<a id="starglance-hub-ops"></a>
### !starglance hub ops

`!starglance hub ops [channel]`

**Who:** admins, or anyone with the manage guild permission

Where op cards go (leave the channel out to stop posting them).

<a id="starglance-hub-role"></a>
### !starglance hub role

`!starglance hub role [role]`

**Who:** admins, or anyone with the manage guild permission

The role pinged 30 minutes before an op starts (leave it out to ping nobody then).

<a id="starglance-issues"></a>
### !starglance issues

`!starglance issues [channel]`

**Who:** admins, or anyone with the manage guild permission

Where the AI's issue reports (bugs and feature requests) go for staff to review (leave the channel out to
stop them). Staff file them as GitHub issues from there; the support role is pinged for each.

<a id="starglance-issues-limit"></a>
### !starglance issues limit

`!starglance issues limit <per_day>`

**Who:** admins, or anyone with the manage guild permission

How many issue reports one person can send to staff in 24 hours (0 for no limit). Support staff (the support
role, mods and anyone with Manage Threads) are never limited.

<a id="starglance-myhub"></a>
### !starglance myhub

`!starglance myhub`

**Who:** everyone · **Also:** `!starglance myhubs`

Your own hub hosted here, by DM: restart it, update it, or pick its release channel (Stable or Beta).

<a id="starglance-support"></a>
### !starglance support

`!starglance support`

**Who:** admins, or anyone with the manage guild permission

Help channels: the AI answers every question asked in them.

<a id="starglance-support-add"></a>
### !starglance support add

`!starglance support add <channel>`

**Who:** admins, or anyone with the manage guild permission

Make a channel a help channel. In a forum each post is answered; in a text channel each new message gets
its own thread. The asker's follow-ups are answered without an @mention.

<a id="starglance-support-remove"></a>
### !starglance support remove

`!starglance support remove <channel>`

**Who:** admins, or anyone with the manage guild permission

Stop answering every question in a help channel (@mentions still work).

<a id="starglance-support-role"></a>
### !starglance support role

`!starglance support role [role]`

**Who:** admins, or anyone with the manage guild permission

The role Ask a human pings (leave it out to ping nobody).

{% endraw %}
