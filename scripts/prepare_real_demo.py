"""Fetch and validate the real historical demo. Raw data stays out of Git."""

import argparse
import json

from jevstock.config import ROOT
from jevstock.historical import build_case
from jevstock.wuxi_case import build_wuxi_case


def main():
    parser = argparse.ArgumentParser()
    # 保留首版的无参数调用，仍然准备上汽资料。
    parser.add_argument("--case", choices=("saic", "wuxi-second"), default="saic")
    parser.add_argument("--refresh", action="store_true", help="重新下载并核对所有来源；失败不会覆盖快照")
    args = parser.parse_args()
    prepare = build_case if args.case == "saic" else build_wuxi_case
    snapshot, receipt = prepare(ROOT, refresh=args.refresh)
    print(
        json.dumps(
            {
                "snapshot": snapshot.id,
                "sha256": snapshot.digest,
                "announcements": len(snapshot.announcements),
                "bars": len(snapshot.bars),
                "reconciliation": receipt["reconciliation"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
