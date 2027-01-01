---
description: "Add a second factor to your sign-in: set it up, use recovery codes, turn it off, sign out everywhere and get back in."
audience: user
verified: 1.4.0
---

# Secure your sign-in with a second factor

*Since 1.5.0.* With a second factor, signing in takes your password and a 6-digit code from an app on your phone. Someone who only knows your password cannot get in.

You find it under **Tools & Admin → Maintenance → Sign-in and devices** (`/manage/sign-in`).

## What you need

- A password for Brick Work (`BW_AUTHENTICATION_PASSWORD`). Without one, the page says so.
- An authenticator app on your phone.
- The right time on your phone. Turn on automatic time.
- The key that encrypts source keys. Set `BW_SECRET_KEY`, or make sure the data folder is writable (see [Settings](../reference/settings.md#login-and-security)).

## Set it up

1. Open **Tools & Admin → Maintenance → Sign-in and devices**.
2. Press **Set up second factor**.
3. Scan the QR code with your authenticator app, or type the key into the app.
4. Enter your **Password** and the **6-digit code from the app**.
5. Press **Turn on second factor**. Until you do this, the second factor is off.
6. Brick Work shows ten recovery codes. Write them down or keep them in a password manager. **Copy all** copies them. They are shown only now.
7. Press the first button below the codes. It takes you back to **Sign-in and devices**.

If the page with the codes did not load, sign in with a code from the app. Then open **Sign-in and devices** and press **New recovery codes**.

Turning it on ends all other sign-ins. This browser stays signed in.

## Sign in

1. Enter your password.
2. On **Enter your code**, enter the 6-digit code from the app.

You have five minutes for the code. After that, enter the password again. Nothing opens between the password and the code.

A code works once. If you used it already, wait for the next one.

## Use a recovery code

Use a recovery code when you do not have your phone. Each one works once.

1. Enter your password.
2. On the code page, press **Use a recovery code**.
3. Enter one of your recovery codes. Dashes and upper or lower case do not matter.

The page **Sign-in and devices** shows how many of your 10 codes are left.

On **Sign-in and devices**, the **6-digit code** fields take a recovery code too.

## Get new recovery codes

1. Open **Sign-in and devices**.
2. Enter your password and a code.
3. Press **New recovery codes**.
4. Save the new codes. The old ones stop working.

## Turn it off

1. Open **Sign-in and devices**.
2. Enter your password and a code.
3. Press **Turn off**.

Browsers that are signed in stay signed in.

## Confirm before risky steps

While the second factor is on, some steps in the browser ask for your password and a code first:

- creating an API token
- restoring a revoked API token

The browser then stays confirmed for 10 minutes. Confirming does not do the step for you: press the button again.

Revoking a token asks for nothing. The command line and the API do not ask.

A confirmation ends when you sign out, or when you turn the second factor on or off.

## Sign out everywhere

1. Open **Sign-in and devices**.
2. Press **Sign out everywhere**.

This ends every sign-in, in this browser too. A sign-in also ends by itself after 30 days.

API tokens and MCP keep working without the second factor. Revoke the tokens you do not need (**Tools & Admin → Maintenance → API tokens**).

## When the phone and the codes are lost

No page can help when you have lost both your phone and your recovery codes. You need access to the machine that runs Brick Work.

1. Set `BW_SECOND_FACTOR=off` in the environment, in the `.env` file or the compose file.
2. Restart Brick Work from the command line: `docker compose up -d`.
3. Sign in with your password alone. The second factor is removed and every earlier sign-in has ended.
4. Remove the setting.
5. Run `docker compose up -d` again.
6. [Set up the second factor](#set-it-up) again.

While the setting is there, you cannot set up a second factor.

## If a code is refused

- Check that your phone's clock is right. Turn on automatic time.
- Wait for the next code. Each code works once.
- After five wrong passwords or codes from one address, that address has to wait. Recovery codes wait too.
- The wait grows, up to five minutes. You can change this with `BW_LOGIN_MAX_FAILURES` and `BW_LOGIN_MAX_DELAY`.
- Wrong codes at sign-in also block the codes from the app there, for everyone who signs in. Someone who knows your password can cause this.
- The pages that ask for password and code together keep a count of their own. A wrong password counts there as well. A block of that count does not block the codes at sign-in.
- During such a block, a recovery code works from an address that is not blocked.
- The wait per address is shared. Wrong tries on those pages also slow down the sign-in page for the same address.
- Behind a proxy, set [`BW_TRUSTED_PROXIES`](../reference/settings.md#login-and-security). Otherwise all visitors count as one address, and one visitor's wrong tries make everybody wait.

On a read-only instance, you can sign in with a code and use **Sign out everywhere**. You cannot set up or change the second factor.
