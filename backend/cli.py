"""命令行入口：python backend/cli.py --help。"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.core import dataset, metadata, refrigerant, state, steam  # noqa: E402
from app.core.errors import DomainError  # noqa: E402


class CLIParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise DomainError("CLI_USAGE_ERROR", message)


def _finite_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"不是有效数字：{text}") from exc
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError("数值必须为有限数，不接受 NaN 或 Infinity")
    return value


def _values(items: list[str]) -> dict[str, float]:
    values: dict[str, float] = {}
    for item in items:
        key, separator, text = item.partition("=")
        key = key.strip()
        if not separator or not key:
            raise DomainError("CLI_USAGE_ERROR", "--set 必须使用 KEY=VALUE 格式")
        if key in values:
            raise DomainError("CLI_USAGE_ERROR", f"参数 {key} 重复指定")
        try:
            values[key] = _finite_float(text)
        except argparse.ArgumentTypeError as exc:
            raise DomainError("CLI_USAGE_ERROR", f"参数 {key}：{exc}") from exc
    return values


def _with_versions(payload: dict) -> dict:
    return {**payload, "versions": metadata.versions()}


def _health(args: argparse.Namespace) -> dict:
    return metadata.health()


def _meta(args: argparse.Namespace) -> dict:
    return metadata.meta()


def _state(args: argparse.Namespace) -> dict:
    pair = tuple(key.lower() for key in args.pair)
    allowed = state.MEDIA[args.medium]["pairs"]
    if pair[0] == pair[1] or not any(set(pair) == set(item) for item in allowed):
        raise DomainError(
            "PARAM_COMBINATION_UNSUPPORTED",
            f"{args.medium} 不支持参数对 {pair[0]}+{pair[1]}",
            {"allowed": allowed},
        )
    values = _values(args.values)
    if set(values) != set(pair):
        raise DomainError(
            "CLI_USAGE_ERROR",
            "--set 必须且只能指定参数对中的两个参数",
            {"required": list(pair), "provided": sorted(values)},
        )
    return _with_versions(state.state_point(
        args.medium, pair, values,
        p_atm_pa=args.p_atm_pa, fluid=args.fluid, reference=args.reference,
    ))


def _steam_saturation(args: argparse.Namespace) -> dict:
    if args.by == "temperature":
        result = steam.saturation_at_temperature(args.value)
    else:
        result = steam.saturation_at_pressure(args.value)
    return _with_versions(result)


def _steam_table(args: argparse.Namespace) -> dict:
    return _with_versions(steam.saturation_table(args.by, args.start, args.end, args.step))


def _refrigerant_saturation(args: argparse.Namespace) -> dict:
    if args.by == "temperature":
        result = refrigerant.saturation_at_temperature(args.fluid, args.value, args.reference)
    else:
        result = refrigerant.saturation_at_pressure(args.fluid, args.value, args.reference)
    return _with_versions(result)


def _refrigerant_superheated(args: argparse.Namespace) -> dict:
    return _with_versions(refrigerant.superheated(
        args.fluid, args.p_pa, args.t_k, args.reference,
    ))


def _add_reference(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--reference", choices=refrigerant.REFERENCES, default="IIR",
                        help="制冷剂焓熵基准，默认 IIR")


def build_parser() -> argparse.ArgumentParser:
    parser = CLIParser(
        prog="hvac-cli",
        description="暖通热力参数查询 CLI。成功时 stdout 输出 JSON；错误时 stderr 输出 JSON。",
        epilog="退出码：0 成功；1 计算或运行错误；2 命令行参数错误。",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    health = commands.add_parser("health", help="版本与运行状态")
    health.set_defaults(handler=_health)

    meta = commands.add_parser("meta", help="单位、工质、介质参数对与工程数据目录")
    meta.set_defaults(handler=_meta)

    state_parser = commands.add_parser("state", help="干空气 / 湿空气 / 制冷剂 / 水 / 蒸汽状态点")
    state_parser.add_argument("--medium", choices=state.MEDIA, required=True)
    state_parser.add_argument("--pair", nargs=2, required=True, metavar=("KEY1", "KEY2"),
                              help="两个独立参数短键，例如 p t、t rh")
    state_parser.add_argument("--set", dest="values", action="append", default=[], required=True,
                              metavar="KEY=VALUE",
                              help="参数值，可重复；温度 K、压力 Pa、比焓 J/kg、比熵 J/(kg·K)")
    state_parser.add_argument("--fluid", help="制冷剂工质，如 R134a；取值见 meta")
    state_parser.add_argument("--p-atm-pa", type=_finite_float, default=101325.0,
                              help="湿空气大气压 Pa，默认 101325")
    _add_reference(state_parser)
    state_parser.set_defaults(handler=_state)

    steam_parser = commands.add_parser("steam", help="水 / 水蒸气查询")
    steam_commands = steam_parser.add_subparsers(dest="steam_command", required=True,
                                                metavar="COMMAND")
    saturation = steam_commands.add_parser("saturation", help="饱和水蒸气单点")
    saturation.add_argument("--by", choices=("temperature", "pressure"), required=True)
    saturation.add_argument("--value", type=_finite_float, required=True,
                            help="temperature 时为 K；pressure 时为 Pa")
    saturation.set_defaults(handler=_steam_saturation)
    table = steam_commands.add_parser("table", help="饱和水蒸气整表")
    table.add_argument("--by", choices=("temperature", "pressure"), required=True)
    table.add_argument("--start", type=_finite_float, required=True)
    table.add_argument("--end", type=_finite_float, required=True)
    table.add_argument("--step", type=_finite_float, required=True,
                       help="temperature 模式单位为 K；pressure 模式单位为 Pa")
    table.set_defaults(handler=_steam_table)

    refrigerant_parser = commands.add_parser("refrigerant", help="制冷剂查询")
    refrigerant_commands = refrigerant_parser.add_subparsers(
        dest="refrigerant_command", required=True, metavar="COMMAND",
    )
    ref_saturation = refrigerant_commands.add_parser("saturation", help="制冷剂饱和性质")
    ref_saturation.add_argument("--fluid", required=True)
    ref_saturation.add_argument("--by", choices=("temperature", "pressure"), required=True)
    ref_saturation.add_argument("--value", type=_finite_float, required=True,
                                help="temperature 时为 K；pressure 时为 Pa")
    _add_reference(ref_saturation)
    ref_saturation.set_defaults(handler=_refrigerant_saturation)
    superheated = refrigerant_commands.add_parser("superheated", help="制冷剂过热蒸汽")
    superheated.add_argument("--fluid", required=True)
    superheated.add_argument("--p-pa", type=_finite_float, required=True)
    superheated.add_argument("--t-k", type=_finite_float, required=True)
    _add_reference(superheated)
    superheated.set_defaults(handler=_refrigerant_superheated)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        dataset.validate()
        payload = args.handler(args)
        output = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except DomainError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, allow_nan=False), file=sys.stderr)
        return 2 if exc.code == "CLI_USAGE_ERROR" else 1
    except Exception as exc:
        error = {"code": "INTERNAL_ERROR", "message": str(exc), "detail": None}
        print(json.dumps(error, ensure_ascii=False, allow_nan=False), file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
