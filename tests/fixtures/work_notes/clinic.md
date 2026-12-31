# Animal clinic booking

A booking page for a vet with three rooms. Python 3.13, Django, SQLite, one small server.

## Basics

- `make run` starts it, `make check` runs every test.
- The calendar is in `clinic/calendar.py`, the mails are in `clinic/mails.py`.

## Shipping a new build

We ship on Mondays.

1) Merge everything into `main` and wait for the green light of the checks.

   If a check is red for a reason that has nothing to do with us, say so in the pull request and run
   it again. Do not merge around it.

2) Freeze the calendar for ten minutes:

   ```sh
   python manage.py freeze --minutes 10
   ```

3) Copy the database file away. `cp db.sqlite3 /srv/keep/$(date +%F).sqlite3`

   a. Look at the size of the copy. Under 20 MB something is missing.
   b. Open it once with `sqlite3 <copy> "select count(*) from visits"`.

4) Pull on the server and run `python manage.py migrate`.

5) Restart with `sudo systemctl restart clinic` and open the page on a phone, not only on the big screen.

6) Unfreeze. The freeze ends by itself, but the banner on the page does not: `python manage.py banner off`.

7) Write a line for the reception into `notes/reception.md`, they do not read pull requests.

## Adding a vet

### 1. Papers

Dr. Amsel checks the licence and gives you the number. It goes into the field `licence`, eight digits.

### 2. Rooms and hours

Give the vet a room in `clinic/fixtures/rooms.json`. Two vets never share a room on the same day, the
page does not check that.

### 3. Photo

A square one, at least 600 pixels, in `static/vets/`. Ask before you use one from the web page of a
former employer.

### 4. Calendar

Run `python manage.py slots <name> --weeks 8`. Without it the vet is on the page and cannot be booked.

### 5. Tell people

Put the vet into the next newsletter and tell the reception two days before the first visit.

## Closing for holidays

Phase A, four weeks before: put the dates into `clinic/closed.json` and run `make check`, a wrong date
has closed us for a whole year once.

Phase B, two weeks before: write to everybody who has a visit in those days, with `python manage.py
move-visits --from <date> --to <date>`. It proposes new dates and does not book them.

Phase C, on the last day: switch the phone to the emergency clinic in the next town, number in the red
folder.

Phase D, on the first day back: switch the phone back and look through the answers that came by mail.

## Deleting a client's data

When a client asks for it in writing we have thirty days.

- [x] Template made (2024)
- [ ] Check who asks. The mail address must be the one in the file, else call them.
- [ ] Export what we have with `python manage.py export-client <id>` and send it, they have a right to it.
- [ ] Keep the bills. The law wants ten years, only name and address stay in them.
- [ ] Run `python manage.py forget <id>`. It clears visits, animals and mails.
- [ ] Search the backups list and note the date when the last backup with the client in it runs out.
- [ ] Answer the client with the date, on paper if they wrote on paper.
- [ ] File the request in `privacy/<year>/`.

## Night duty

* Take the red phone at 19:00 and call it once from your own.
* Read the list of animals that stay overnight, it hangs at room 2.
* Look at each of them at 22:00, 02:00 and 06:00 and write the time on the card.
    * A cat that does not eat is noted, not woken.
    * A dog with a drip gets a look every hour.
* For an emergency call Dr. Amsel first, then Dr. Fink. Never the owner before one of them has said so.
* Medicine leaves the cabinet only with two signatures, at night the second one is taken in the morning.
* At 07:00 hand over in person. A note on the desk is no handover.

## Import from the old system

Step 1 - export the clients in the old program under File, Export, and choose "UTF-8", not "Windows".
Step 2 - run `python tools/clean.py clients.csv`. It drops the rows without a phone number into rest.csv.
Step 3 - look at rest.csv by hand. Everything with a visit in the last year is kept.
Step 4 - load it with `python manage.py load clients.csv --try`. It writes nothing and prints what it would do.
Step 5 - load it for real without `--try`, in the evening, when nobody books.
Step 6 - compare ten clients by eye with the old program, animals included.
Step 7 - lock the old program with a new password, so that nobody writes into it by habit.

## Colours and words

- Green for free, grey for taken, never red. Red scares people with a sick animal.
- We say "visit", never "appointment" and never "slot" on the page.
- Names of animals come before names of owners.
- Times are written 14:30, without "h" and without am or pm.
- Mistakes are ours in every text: "We could not find it", never "You entered a wrong one".
- No exclamation marks, also not in the birthday mail.
- Buttons are verbs: Book, Move, Cancel.
- Every picture has a text for people who cannot see it.
- The emergency number is on every page, also on the one for errors.
