"""Fills an empty database with a small, made-up online shop.

    python -m sql_mcp_server.sample sqlite:///examples/shop.db
    python -m sql_mcp_server.sample postgresql://user:password@localhost/shop

Every name and number is invented. The seed is fixed, so the data is always the same.
"""

import datetime as dt
import random
import sqlite3
import sys

import psycopg

SCHEMA = [
    """CREATE TABLE customers (
        id INTEGER PRIMARY KEY, name VARCHAR(80) NOT NULL, city VARCHAR(40) NOT NULL, joined_on DATE NOT NULL
    )""",
    """CREATE TABLE products (
        id INTEGER PRIMARY KEY, name VARCHAR(80) NOT NULL, category VARCHAR(40) NOT NULL,
        price NUMERIC(10, 2) NOT NULL
    )""",
    """CREATE TABLE orders (
        id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers (id),
        ordered_on DATE NOT NULL, status VARCHAR(20) NOT NULL
    )""",
    """CREATE TABLE order_items (
        order_id INTEGER NOT NULL REFERENCES orders (id),
        product_id INTEGER NOT NULL REFERENCES products (id),
        quantity INTEGER NOT NULL, unit_price NUMERIC(10, 2) NOT NULL, PRIMARY KEY (order_id, product_id)
    )""",
]

FIRST = ["Arlo", "Bina", "Caro", "Dev", "Esha", "Faro", "Gita", "Hugo", "Ines", "Joya"]
LAST = ["Amberly", "Brook", "Cedar", "Dune", "Elm", "Finch"]
CITIES = ["Dhaka", "Chattogram", "Sylhet", "Khulna"]
PRODUCTS = [
    ("Clay Mug", "Kitchen", 6.5),
    ("Bamboo Tray", "Kitchen", 14.0),
    ("Steel Bottle", "Kitchen", 18.25),
    ("Jute Bag", "Accessories", 9.0),
    ("Canvas Belt", "Accessories", 12.5),
    ("Wool Scarf", "Accessories", 21.0),
    ("Dot Notebook", "Stationery", 4.75),
    ("Gel Pen Set", "Stationery", 7.2),
    ("Desk Calendar", "Stationery", 11.0),
    ("Table Lamp", "Home", 34.9),
    ("Wall Clock", "Home", 27.0),
    ("Floor Cushion", "Home", 23.6),
]


def build_rows() -> dict[str, list[tuple]]:
    rng = random.Random(2026)
    start = dt.date(2026, 1, 1)

    def day(limit: int) -> str:
        return (start + dt.timedelta(days=rng.randrange(limit))).isoformat()

    customers = [
        (i + 1, f"{first} {last}", rng.choices(CITIES, [5, 3, 2, 1])[0], day(180))
        for i, (first, last) in enumerate((f, x) for f in FIRST for x in LAST)
    ]
    products = [(i + 1, *product) for i, product in enumerate(PRODUCTS)]
    orders, items = [], []
    for order_id in range(1, 401):
        status = rng.choices(["delivered", "shipped", "cancelled"], [8, 1, 1])[0]
        orders.append((order_id, rng.randint(1, len(customers)), day(365), status))
        for product in rng.sample(products, rng.randint(1, 3)):
            items.append((order_id, product[0], rng.randint(1, 4), product[3]))
    return {"customers": customers, "products": products, "orders": orders, "order_items": items}


def load(url: str) -> dict[str, int]:
    is_sqlite = url.startswith("sqlite:///")
    connection = sqlite3.connect(url.removeprefix("sqlite:///")) if is_sqlite else psycopg.connect(url)
    mark = "?" if is_sqlite else "%s"
    rows = build_rows()
    try:
        cursor = connection.cursor()
        for statement in SCHEMA:
            cursor.execute(statement)
        for table, records in rows.items():
            marks = ", ".join([mark] * len(records[0]))
            cursor.executemany(f"INSERT INTO {table} VALUES ({marks})", records)  # noqa: S608
        connection.commit()
    finally:
        connection.close()
    return {table: len(records) for table, records in rows.items()}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m sql_mcp_server.sample <database url>")
    print(load(sys.argv[1]))
