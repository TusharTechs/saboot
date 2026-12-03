# A phone number for Saboot (Twilio, about 5 minutes)

The phone bridge is built and tested (`saboot/phone.py`, `tests/test_phone.py`): a call to a Twilio number streams
into the same pipeline as the web app, with caller ID, the noise gate, barge-in and every tool. It stays off until
the service has a Twilio auth token.

1. Create a Twilio account (twilio.com). Trial credit covers the demo.
2. Buy a voice-capable number. A US number works immediately and costs about $1–2 a month; callers in India pay
   international rates to reach it. An Indian (+91) number needs Twilio's regulatory documents for India.
3. Phone Numbers → your number → Voice configuration → "A call comes in": **Webhook**,
   `https://saboot-120836375950.us-east4.run.app/twilio/voice`, **HTTP POST**. Save.
4. Copy the account's **Auth Token** (Console → Account info) into `.env` as `TWILIO_AUTH_TOKEN=…` (never commit it).
5. Run `scripts/deploy.sh voice`. The deploy passes the token and the public URL to the service.
6. On a trial account, Twilio only connects calls from numbers you have verified (Console → Verified Caller IDs):
   add the phones you'll demo from, or upgrade the account.

Call the number. If you call from a registered demo mobile (see the "Calling from" list in the app), Saboot greets you
by name. Every webhook is checked against Twilio's signature, and the media stream only accepts that call's token.
