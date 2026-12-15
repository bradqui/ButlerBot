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

**Who:** admins, or anyone with the manage guild permission · **Also:** `!sg`

Starglance help: what the AI knows about Starglance, and the help channels it answers in.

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

`!starglance hosting terms [text]`

**Who:** admins, or anyone with the manage guild permission

Show the hosting terms, set them (type them, or attach a .txt file), or `reset` them to the starter draft.
Requesters must agree to them.

<a id="starglance-hub"></a>
### !starglance hub

`!starglance hub`

**Who:** admins, or anyone with the manage guild permission

Connect this server to your org's Starglance hub: op cards, reminders, `!fleet` and fleet alerts.

<a id="starglance-hub-alerts"></a>
### !starglance hub alerts

`!starglance hub alerts [channel]`

**Who:** admins, or anyone with the manage guild permission

Where fleet alerts go: someone downed, or a ship lost (leave the channel out to turn them off).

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
