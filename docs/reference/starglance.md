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
