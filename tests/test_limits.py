from decimal import Decimal
from types import SimpleNamespace as Obj

import pytest

from archscope.limits import Ledger, Usage, inventory, metered


def test_month(tmp_path):
    db = tmp_path / "a.sqlite"
    ledger = Ledger(db, "a")
    rt = Obj(
        monthly=(ledger, Decimal(1)),
        input_rate=Decimal(1),
        output_rate=Decimal(2),
        calls=0,
        usage=Usage(),
    )
    metered(rt, Decimal("0.9"), lambda: {"usage": {"inputTokens": 100000, "outputTokens": 100000}})
    assert Decimal(ledger.update(0)[1]) == Decimal("0.3")
    with pytest.raises(ValueError, match="budget"):
        metered(rt, Decimal("0.8"), lambda: pytest.fail())
    with pytest.raises(OSError):
        metered(rt, Decimal("0.7"), lambda: (_ for _ in ()).throw(OSError()))
    assert Decimal(ledger.update(0)[1]) == 1
    assert Ledger(db, "b").update(0)[1] == "0"
    assert ledger.update(0, month="2001-01")[1] == "0"


def test_inventory_cache():
    p = Obj(inventory={})
    opts = Obj(mode="verify", cache_minutes=1)
    target = Obj(profile="p", account="a", region="r", stacks={})

    def read(*args):
        return {"calls": 1, "coverage": {"ec2": "complete"}, "items": []}

    def get():
        return inventory(read, opts, target, 1, p)

    get()["items"].append(1)
    assert get()["cached"] and not get()["items"]
    target.account = "b"
    assert get()["calls"] == 1
    opts.cache_minutes = 0
    assert get()["calls"] == 1
