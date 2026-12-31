# Lantern shop

An online shop for lamps. Node 22, Postgres 16, one server in Frankfurt.

## Commands

- `npm run dev` starts the shop on port 4000.
- `npm test` runs the unit tests.

## Release

How we release the shop. Do every step in this order.

1. Run `npm test` and `npm run e2e`. Both have to be green, a red one stops the release.
2. Raise the version in package.json and in docs/version.txt. Both files have to say the same.
3. Write the changelog entry in CHANGELOG.md, in plain words, and ask Mira for a second look.
4. Run `npm run build` and look at dist/size.txt. More than 400 kB stops the release.
5. Back up the orders database with `scripts/backup.sh orders` before anything goes out.
6. Run the migrations on staging with `scripts/migrate.sh staging` and open /health there.
7. Tag the commit `shop-v<version>` and push the tag. Never move a tag that is out.
8. Deploy with `scripts/deploy.sh production`, never on a Friday after 14:00.
9. Watch the error rate for 15 minutes. Above 1 percent: `scripts/rollback.sh` at once.
10. Tell the support channel which version is live and what changed for customers.

### Who may release

Mira and Tom. Everybody else asks one of them first, in the release channel and not by mail.

## Outage

When the shop is down, open a new file in `incidents/` and tick these off one by one:

- [ ] Say "I take it" in the ops channel, so that two people do not work against each other.
- [ ] Open the status page and set it to "We are looking into it", within five minutes.
- [ ] Look at `journalctl -u lantern -n 200` for the first error, not for the last one.
- [ ] Check the disk with `df -h`. A full /var has been the cause three times.
- [ ] Restart the service once, never twice. A second restart loses the queue of open orders.
- [ ] If it does not come back, switch the DNS record to the standby server in Paris.
- [ ] Write down each step with its time while you do it, not afterwards.
- [ ] When it is up again, set the status page to green and thank whoever helped.
- [ ] Send Mira the incident file on the same day.

## New payment method

What it takes to add one, for example Twint.

### Step 1: Contract

Ask Ines for the contract with the provider. No code before it is signed. It says which countries we
may offer it in, and what a refund costs.

### Step 2: Keys

Put the test key into the vault under `payments/<name>/test`. Never into the .env of the project, and
never the live key before step 6.

### Step 3: Adapter

Copy `src/pay/card.ts` to `src/pay/<name>.ts` and fill the four functions. `refund` is not optional,
the law wants it.

### Step 4: Webhook

Add the route in `src/pay/webhooks.ts` and check the signature before anything else is read. An
unsigned call gets a 400 and is logged.

### Step 5: Trial

Buy one lamp for one cent on staging, then refund it. Both have to stand in the ledger, with the same
order number.

### Step 6: Go live

Ask Ines for the live key, switch the flag `pay_<name>` on for one country, and look at the ledger the
next morning before the others follow.

## Restore a backup

Order matters here, the shop writes while you work:

- Stop the writers first with `systemctl stop lantern-worker`, or new orders vanish.
- Pick the dump from `/backup/daily`. The newest one that has a `.ok` file beside it, never one without.
- Create an empty database beside the live one:
  ```sh
  createdb lantern_restore
  pg_restore -d lantern_restore /backup/daily/<file>
  ```
- Compare the number of orders in both. A gap of more than one day means the wrong dump.
- Swap the names in one go with `scripts/swap_db.sh`, it keeps the old one as lantern_old.
- Start the writers again and place one test order.
- Drop lantern_old after seven days, not before.

## Move a customer

Merging two customer accounts is done by hand.

First ask the customer by mail which of the two addresses stays. Without a written answer nothing is
moved, because the other address loses its login.

Then lock both accounts in the back office with the switch "frozen", so that no order comes in while
you work on them.

After that run `scripts/merge_customer.js --keep <id> --drop <id> --dry` and read the list it prints.
It must name every open order of the dropped account.

When the list is right, run it again without `--dry`. It takes about a minute and must not be
interrupted.

At the end unfreeze the account that stays, and write the ticket number into its notes field.

## Server update

### Prepare

Announce it in the ops channel a day before. Choose a morning between Tuesday and Thursday, before
eight. Make a snapshot of the machine in the console and wait until it says "ready".

### Install

Log in as `deploy`, run `sudo apt update && sudo apt upgrade`, and answer "keep the local version" for
every question about nginx.conf. Our file has the rate limits in it.

### Reboot

Drain the load balancer first with `scripts/drain.sh`. Reboot, wait for ssh, then undo the drain with
`scripts/drain.sh --back`.

### Afterwards

Open the shop, search for "lamp", put one into the cart. Then delete the snapshot from last month, each
one costs four euros.

## Monthly invoice run

| When | What | Who |
|---|---|---|
| 1st, morning | Close the month in the ledger with `ledger close <month>` | Ines |
| 1st, noon | Export the open orders to `exports/<month>.csv` and check the total against the ledger | Tom |
| 2nd | Run `invoices build <month>` and read the ten biggest ones by eye | Tom |
| 2nd, evening | Send them with `invoices send <month> --real`, never without a look at the test mail | Ines |
| 5th | Chase the bounced mails, the list is in `exports/bounced.csv` | Tom |
| 15th | Send the reminder to everybody who has not paid, with `invoices remind <month>` | Ines |

## Renew the certificate

Once a year, by hand, because the provider has no API:

```sh
# make a new key, never use the old one again
openssl genrsa -out /etc/ssl/lantern/new.key 4096
# the request, the answers stand in docs/cert.txt
openssl req -new -key /etc/ssl/lantern/new.key -out /tmp/lantern.csr
# upload the request on the provider's page, wait for the mail, save the file as new.crt
sudo cp ~/Downloads/new.crt /etc/ssl/lantern/new.crt
# both lines have to print the same number
openssl x509 -noout -modulus -in /etc/ssl/lantern/new.crt | openssl md5
openssl rsa -noout -modulus -in /etc/ssl/lantern/new.key | openssl md5
# only then swap and reload
sudo mv /etc/ssl/lantern/new.key /etc/ssl/lantern/live.key
sudo mv /etc/ssl/lantern/new.crt /etc/ssl/lantern/live.crt
sudo nginx -t && sudo systemctl reload nginx
```

## House rules

- No order is ever deleted, it is cancelled. The tax office wants ten years of them.
- Prices are integers in cents. A float in a price is a bug, also in a test.
- Customer mails go out between 8 and 20 o'clock, never at night.
- Every text on the page exists in German, French and English before it goes out.
- No tracking without consent, also not "only for a test".
- A pull request has one reviewer, a payment one has two.
- Logs hold no mail address and no name, only the customer number.
- New packages need a yes from Mira, small ones too.
- The admin page never opens outside the office network.
- Pictures of lamps are ours or paid for, never from a search.

## History

The shop started in 2019 as a weekend project. The first server stood under Tom's desk until 2021.
