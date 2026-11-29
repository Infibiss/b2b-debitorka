"""Amounts in Russian words for documents: «сто двадцать пять тысяч пятьдесят рублей 50 копеек»."""

UNITS = ('', 'один', 'два', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять')
UNITS_FEMININE = ('', 'одна', 'две', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять')
TEENS = ('десять', 'одиннадцать', 'двенадцать', 'тринадцать', 'четырнадцать', 'пятнадцать',
         'шестнадцать', 'семнадцать', 'восемнадцать', 'девятнадцать')
TENS = ('', '', 'двадцать', 'тридцать', 'сорок', 'пятьдесят', 'шестьдесят', 'семьдесят', 'восемьдесят', 'девяносто')
HUNDREDS = ('', 'сто', 'двести', 'триста', 'четыреста', 'пятьсот', 'шестьсот', 'семьсот', 'восемьсот', 'девятьсот')
# (forms for 1, 2–4, 5–20, feminine)
SCALES = ((('', '', ''), False), (('тысяча', 'тысячи', 'тысяч'), True), (('миллион', 'миллиона', 'миллионов'), False),
          (('миллиард', 'миллиарда', 'миллиардов'), False), (('триллион', 'триллиона', 'триллионов'), False))


def plural(number, forms):
    tail = number % 100
    if 11 <= tail <= 19:
        return forms[2]
    return forms[0] if tail % 10 == 1 else forms[1] if 2 <= tail % 10 <= 4 else forms[2]


def triple(number, feminine):
    words = [HUNDREDS[number // 100]]
    tail = number % 100
    if 10 <= tail <= 19:
        words.append(TEENS[tail - 10])
    else:
        words += [TENS[tail // 10], (UNITS_FEMININE if feminine else UNITS)[tail % 10]]
    return [word for word in words if word]


def integer_words(number):
    if number == 0:
        return 'ноль'
    parts, index = [], 0
    while number:
        chunk = number % 1000
        if chunk:
            forms, feminine = SCALES[index]
            parts.insert(0, ' '.join(triple(chunk, feminine) + ([plural(chunk, forms)] if index else [])))
        number //= 1000
        index += 1
    return ' '.join(parts)


def rubles_in_words(kopeks):
    """Integer kopeks to words, first letter capitalised, kopeks as digits."""
    rubles, rest = divmod(int(kopeks), 100)
    text = f"{integer_words(rubles)} {plural(rubles, ('рубль', 'рубля', 'рублей'))} {rest:02d} {plural(rest, ('копейка', 'копейки', 'копеек'))}"
    return text[:1].upper() + text[1:]
