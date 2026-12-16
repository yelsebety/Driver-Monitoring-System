"""Checks an Egyptian national ID number (14 digits) and a driving licence number.

An Egyptian national ID number is built like this:
    2 990115 01 2345 6
    | |      |  |    `- check digit
    | |      |  `------ serial (the 13th digit: odd = male, even = female)
    | |      `--------- governorate of birth (01 Cairo, 02 Alexandria, ... 88 abroad)
    | `---------------- birth date YYMMDD
    `------------------ century: 2 = 1900s, 3 = 2000s
We check the length, the century, that the birth date is a real date in the
past, and the governorate code. This catches typing mistakes; it cannot prove
that the number really belongs to the driver (that is what the admin's approval
of the photo is for).
"""

from datetime import date

GOVERNORATES = {
    "01", "02", "03", "04", "11", "12", "13", "14", "15", "16", "17", "18", "19",
    "21", "22", "23", "24", "25", "26", "27", "28", "29", "31", "32", "33", "34", "35", "88",
}


def clean_number(value: str) -> str:
    """Removes spaces and dashes, and turns Arabic-Indic digits into 0-9."""
    arabic = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    return "".join(str(value or "").translate(arabic).split()).replace("-", "").upper()


def check_national_id(value: str, today: date | None = None) -> str:
    """The clean 14-digit number, or ValueError with a message for the driver."""
    n = clean_number(value)
    if len(n) != 14 or not n.isdigit():
        raise ValueError("The national ID number must have exactly 14 digits.")
    if n[0] not in "23":
        raise ValueError("The national ID number must start with 2 or 3.")
    year = (1900 if n[0] == "2" else 2000) + int(n[1:3])
    try:
        born = date(year, int(n[3:5]), int(n[5:7]))
    except ValueError:
        raise ValueError("The birth date inside the national ID number is not a real date.")
    if born >= (today or date.today()):
        raise ValueError("The birth date inside the national ID number is in the future.")
    if n[7:9] not in GOVERNORATES:
        raise ValueError("The governorate code (digits 8-9) of the national ID number is not valid.")
    return n


def check_licence_number(value: str) -> str:
    n = clean_number(value)
    if not (4 <= len(n) <= 20) or not n.isalnum():
        raise ValueError("The licence number must have 4 to 20 letters or digits.")
    return n


def mask(number: str) -> str:
    """'29901150123456' -> '2990******3456' (what observers see)."""
    if len(number) <= 6:
        return number[0] + "*" * (len(number) - 1)
    return number[:4] + "*" * (len(number) - 8) + number[-4:] if len(number) > 8 \
        else number[:2] + "*" * (len(number) - 4) + number[-2:]
