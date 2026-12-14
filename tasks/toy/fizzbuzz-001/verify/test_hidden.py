from fizz import fizzbuzz


def test_empty():
    assert fizzbuzz(0) == []


def test_first_five():
    assert fizzbuzz(5) == ["1", "2", "Fizz", "4", "Buzz"]


def test_fifteen():
    assert fizzbuzz(15)[-1] == "FizzBuzz"
    assert len(fizzbuzz(15)) == 15


def test_types():
    assert all(isinstance(x, str) for x in fizzbuzz(30))
