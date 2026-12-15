# MattoPhoto receiver + "Send new photos" Shortcut

One tap on the iPhone (or an automation that taps for you) sends every photo and video
taken since the last run to a folder on the laptop, over your home Wi-Fi. No picking.

- **Laptop:** `mattophoto_receiver.py`, a small program that waits for photos and saves them.
- **iPhone:** a Shortcut you build once in the Shortcuts app (steps below).

Photos arrive as originals (HEIC stays HEIC, with all metadata). Anything the laptop
already has is skipped, so re-running after an interrupted transfer is safe.

## 1. Laptop: start the receiver

You need Python 3.8 or newer. On a Mac it's usually there already (`python3 --version` in
Terminal). On Windows, install it from python.org or the Microsoft Store.

```
python3 mattophoto_receiver.py
```

(On Windows: `py mattophoto_receiver.py`.)

It prints something like:

```
MattoPhoto receiver
  Saving into: /Users/you/Pictures/MattoPhoto
  Token:       0DCmJ8M4cuDj_gMj
  Laptop address for the Shortcut (use whichever works on your Wi-Fi):
    http://192.168.1.23:8765
    http://my-laptop.local:8765
```

Keep the window open while the phone sends. Note the **token** and an **address**: the
Shortcut needs both. The `.local` address keeps working when the router gives the laptop a
new IP, so prefer it if it works.

If the system asks whether Python may accept incoming network connections, allow it
(on Windows, tick **Private networks**).

Options: `--folder PATH` to save somewhere else, `--first-days 90` to have the very first
run go back 90 days instead of 30, `--reset` to forget the last sync and go back again.

## 2. iPhone: build the Shortcut (once)

Open **Shortcuts**, tap **+**, name it **Send new photos**, then add these actions in order.
Replace `LAPTOP` with the address from step 1 and `TOKEN` with the token.

1. **Date**: leave it as *Current Date*.
2. **Format Date**: Date = *Date* from step 1, Date Format = **ISO 8601**, and turn on
   **Include ISO 8601 Time**. Long-press the result and **Rename** it to `Started`.
3. **Get Contents of URL**: `http://LAPTOP:8765/last`
   - Show More → Method **GET**, Headers: add `X-Token` = `TOKEN`.
4. **Get Dates from Input**: input = *Contents of URL*.
5. **Find Photos**:
   - Add filter: **Date Taken** (some iOS versions call it **Creation Date**) **is after**
     → tap the value and choose the *Dates* variable from step 4.
   - Sort by the same date, **Oldest First**. Leave Limit off.
6. **Repeat with Each** item in *Photos*. Inside the repeat:
   - **Get Contents of URL**: `http://LAPTOP:8765/upload`
     - Method **POST**
     - Headers: `X-Token` = `TOKEN`, and `X-Filename` = *Repeat Item* → tap it → **Name**
     - Request Body **File**, File = *Repeat Item*
7. After **End Repeat**: **Get Contents of URL**: `http://LAPTOP:8765/done`
   - Method **POST**, Headers `X-Token` = `TOKEN`
   - Request Body **JSON**: add a Text field `since` = the `Started` variable from step 2.
8. Optional: **Show Notification** "Photos sent to laptop".

The first run asks for permission to access Photos and the **local network**: allow both.

Run it. The receiver window lists each file (`+` saved, `=` already had it) and ends with
`Sync finished: N saved, M skipped`.

Why the start time is sent at the end: the laptop only moves the "last sync" mark forward
when the whole run finished. If the run stops halfway (Wi-Fi drops, phone locks), the next
run starts from the same point and the laptop skips what it already received.

## 3. Optional: make it automatic

In Shortcuts → **Automation** → **+** → **Create Personal Automation**:

- **Wi-Fi** → choose your home network (sends when you get home), or
- **Time of Day** → e.g. 21:00 daily,

then pick **Send new photos** and choose **Run Immediately**. If the receiver isn't running
at that moment, the run fails harmlessly and the next one catches up.

To start the receiver with the laptop: on a Mac, add a small `.command` file that runs it
to Login Items; on Windows, put a shortcut to `py mattophoto_receiver.py` in the Startup
folder (`Win+R`, `shell:startup`).

## Notes

- The token stops other devices on the Wi-Fi from writing into your folder. It lives in
  `.mattophoto/token.txt` inside the save folder; delete that file and restart to get a new one.
- Both devices must be on the same network. Guest networks and some office/hotel Wi-Fi
  block devices from reaching each other.
- Photos only stored in iCloud ("Optimize iPhone Storage") are downloaded by the phone first,
  which can make the first run slow.
- The receiver keeps its bookkeeping in the hidden `.mattophoto` folder inside the save folder.
