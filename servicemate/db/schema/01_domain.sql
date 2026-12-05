-- STUB — owner: B — replace with the real implementation
CREATE TABLE customers (customer_id TEXT PRIMARY KEY, name TEXT, phone TEXT);
CREATE TABLE pets (pet_id TEXT PRIMARY KEY, customer_id TEXT REFERENCES customers,
                   name TEXT, species TEXT, size TEXT CHECK (size IN ('small','medium','large')));
