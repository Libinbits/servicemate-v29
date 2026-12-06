"""Create the database: python -m servicemate.db.seed --reset

All data is synthetic. Test cases rely on these facts:
- C001 Asha owns P001 Bruno (large dog); C002 owns two pets.
- B1001: Bruno's bath on Fri 4 Dec 11:00 (Ravi, 90 min).
- Every 10:00 90-minute slot on 21 Dec is taken (B1002, B1003);
  free 90-minute slots that day include 11:00, 11:30, 14:00 (SL-2026-12-21-1400-Anu) and 16:00.
- P004 Rocky (C003) already has 2 upcoming bookings (active-limit case).
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

from servicemate.config import CFG, path
from servicemate.db import connection

SCHEMA_DIR = Path(__file__).resolve().parent / "schema"

FIRST_DAY, LAST_DAY = date(2026, 12, 1), date(2026, 12, 31)
CREATED_AT = "2026-11-20T10:00"

CUSTOMERS = ["Asha", "Rahul", "Priya", "Vikram", "Neha",
             "Arjun", "Kavya", "Rohan", "Divya", "Sameer"]

PETS = [  # pet_id, customer_id, name, species, size
    ("P001", "C001", "Bruno", "dog", "large"),
    ("P002", "C002", "Coco", "dog", "small"),
    ("P003", "C002", "Milo", "cat", "medium"),
    ("P004", "C003", "Rocky", "dog", "large"),
    ("P005", "C004", "Luna", "cat", "small"),
    ("P006", "C005", "Max", "dog", "large"),
    ("P007", "C006", "Bella", "dog", "medium"),
    ("P008", "C007", "Simba", "cat", "medium"),
    ("P009", "C008", "Daisy", "dog", "small"),
    ("P010", "C009", "Oscar", "rabbit", "small"),
    ("P011", "C010", "Charlie", "dog", "medium"),
    ("P012", "C006", "Leo", "dog", "large"),
    ("P013", "C008", "Pepper", "dog", "medium"),
    ("P014", "C010", "Nala", "cat", "small"),
]

# Same daily pattern every day: (start, minutes). Gaps are breaks.
GROOMER_DAY = {
    "Anu": [("09:00", 45), ("10:00", 90), ("11:30", 90), ("13:00", 45), ("14:00", 90),
            ("15:30", 45), ("16:15", 45), ("17:00", 90)],
    "Ravi": [("09:00", 45), ("09:45", 45), ("11:00", 90), ("12:30", 45), ("13:15", 45),
             ("14:00", 45), ("14:45", 90), ("16:15", 45), ("17:00", 90)],
    "Meera": [("09:00", 45), ("10:00", 90), ("11:30", 45), ("12:15", 45), ("13:00", 90),
              ("14:30", 45), ("15:15", 45), ("16:00", 90), ("17:30", 90)],
}

BOOKINGS = [  # booking_ref, pet_id, (date, start, groomer), service, status
    ("B1001", "P001", ("2026-12-04", "11:00", "Ravi"), "bath", "booked"),
    ("B1002", "P004", ("2026-12-21", "10:00", "Anu"), "full_groom", "booked"),
    ("B1003", "P006", ("2026-12-21", "10:00", "Meera"), "haircut", "booked"),
    ("B1004", "P004", ("2026-12-15", "11:00", "Ravi"), "bath", "booked"),
    ("B1005", "P002", ("2026-12-10", "09:00", "Anu"), "nail_trim", "cancelled"),
    ("B1006", "P007", ("2026-12-08", "11:30", "Anu"), "haircut", "booked"),
]

FAQ = [  # question, answer, keywords
    ("What are your opening hours?",
     "We are open every day from 09:00 to 19:00.",
     "open,opening,hours,time,timing,close,closing,when,today,sunday,weekend"),
    ("What services do you offer and what do they cost?",
     "Bath (45 min) Rs 600, nail trim (30 min) Rs 300, haircut (60 min) Rs 900, "
     "full groom (90 min) Rs 1500. Large dogs add Rs 300.",
     "services,service,price,prices,cost,charge,fee,rate,bath,nail,trim,haircut,groom,offer"),
    ("What should I bring?",
     "Bring your pet on a leash or in a carrier, plus its vaccination card. "
     "We provide shampoo and towels.",
     "bring,need,carry,leash,carrier,shampoo,towel"),
    ("Do pets need to be vaccinated?",
     "Yes. Dogs need rabies and DHPP, cats need rabies and FVRCP, all up to date.",
     "vaccine,vaccination,vaccinated,rabies,shots,health,certificate"),
    ("What if I am late?",
     "We hold your slot for 15 minutes. After that we may need to shorten or move it.",
     "late,delay,delayed,traffic,arrive,arrival"),
    ("Where are you located?",
     "Pawfect Grooming, 12 Park Lane, Indiranagar, Bengaluru. Free parking at the back.",
     "where,location,located,address,find,parking,directions"),
    ("How can I pay?",
     "We accept cash, UPI and all major cards at the counter after the groom.",
     "pay,payment,cash,card,upi,methods"),
    ("What is your cancellation policy?",
     "You can cancel free of charge up to 2 hours before the appointment.",
     "cancel,cancellation,policy,refund,reschedule,change"),
    ("When can I pick up my pet?",
     "Right after the service ends. We call you 10 minutes before your pet is ready.",
     "pick,pickup,collect,ready,done,finish"),
    ("Do you groom puppies?",
     "Yes, from 12 weeks old once the first vaccinations are done. "
     "We recommend a short bath or nail trim first.",
     "puppy,puppies,young,kitten,age,old,weeks"),
]


def slot_id(day: str, start: str, groomer: str) -> str:
    """Return the slot id for a groomer's slot, e.g. SL-2026-12-21-1400-Anu."""
    return f"SL-{day}-{start.replace(':', '')}-{groomer}"


def _slot_rows() -> list[tuple]:
    rows, day = [], FIRST_DAY
    while day <= LAST_DAY:
        for groomer, pattern in GROOMER_DAY.items():
            for start, minutes in pattern:
                rows.append((slot_id(day.isoformat(), start, groomer), groomer,
                             day.isoformat(), start, minutes))
        day += timedelta(days=1)
    return rows


def reset() -> None:
    """Delete the DB file, run every schema/*.sql in order, insert the seed data. Returns None."""
    db = path(CFG["app"]["db_path"])
    if db.exists():
        db.unlink()
    conn = connection.get()
    for sql_file in sorted(SCHEMA_DIR.glob("*.sql")):
        conn.executescript(sql_file.read_text(encoding="utf-8"))
    conn.executemany("INSERT INTO customers VALUES (?, ?, ?)",
                     [(f"C{i:03d}", name, f"+91-90000-000{i:02d}")
                      for i, name in enumerate(CUSTOMERS, start=1)])
    conn.executemany("INSERT INTO pets VALUES (?, ?, ?, ?, ?)", PETS)
    conn.executemany("INSERT INTO groomers VALUES (?, ?)", [(g, g) for g in GROOMER_DAY])
    conn.executemany("INSERT INTO services VALUES (?, ?)",
                     list(CFG["rules"]["service_minutes"].items()))
    conn.executemany("INSERT INTO slots VALUES (?, ?, ?, ?, ?)", _slot_rows())
    conn.executemany("INSERT INTO bookings VALUES (?, ?, ?, ?, ?, NULL, ?)",
                     [(ref, pet, slot_id(*slot), service, status, CREATED_AT)
                      for ref, pet, slot, service, status in BOOKINGS])
    conn.executemany("INSERT INTO faq (question, answer, keywords) VALUES (?, ?, ?)", FAQ)
    conn.commit()
    conn.close()


def main() -> None:
    """CLI entry point. Returns None."""
    ap = argparse.ArgumentParser(description="Seed the ServiceMate database")
    ap.add_argument("--reset", action="store_true", help="delete and recreate the DB")
    args = ap.parse_args()
    if args.reset:
        reset()
        print(f"Seeded {path(CFG['app']['db_path'])}")
    else:
        print("Nothing to do. Use --reset.")


if __name__ == "__main__":
    main()
