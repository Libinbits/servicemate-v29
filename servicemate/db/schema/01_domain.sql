-- Domain tables (owner B). Dates are 'YYYY-MM-DD', times 'HH:MM'.
CREATE TABLE customers (
  customer_id TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  phone       TEXT
);

CREATE TABLE pets (
  pet_id      TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL REFERENCES customers,
  name        TEXT NOT NULL,
  species     TEXT NOT NULL,
  size        TEXT NOT NULL CHECK (size IN ('small', 'medium', 'large'))
);

CREATE TABLE groomers (
  groomer_id TEXT PRIMARY KEY,
  name       TEXT NOT NULL
);

CREATE TABLE services (
  service TEXT PRIMARY KEY,
  minutes INTEGER NOT NULL
);

CREATE TABLE slots (
  slot_id    TEXT PRIMARY KEY,
  groomer_id TEXT NOT NULL REFERENCES groomers,
  date       TEXT NOT NULL,
  start      TEXT NOT NULL,
  minutes    INTEGER NOT NULL CHECK (minutes IN (45, 90))
);
CREATE INDEX idx_slots_date ON slots(date, start);

CREATE TABLE bookings (
  booking_ref TEXT PRIMARY KEY,
  pet_id      TEXT NOT NULL REFERENCES pets,
  slot_id     TEXT NOT NULL REFERENCES slots,
  service     TEXT NOT NULL REFERENCES services,
  status      TEXT NOT NULL CHECK (status IN ('booked', 'cancelled')),
  idem_key    TEXT UNIQUE,
  created_at  TEXT NOT NULL
);
CREATE INDEX idx_bookings_pet ON bookings(pet_id, status);
CREATE INDEX idx_bookings_slot ON bookings(slot_id, status);

CREATE TABLE faq (
  faq_id   INTEGER PRIMARY KEY,
  question TEXT NOT NULL,
  answer   TEXT NOT NULL,
  keywords TEXT NOT NULL
);
