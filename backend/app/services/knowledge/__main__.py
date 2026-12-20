"""Local command only. Preview is the default; a real request requires --run-model."""
import argparse
import asyncio
import json
import sys

from pydantic import ValidationError

from app.services.model_settings import ModelSettingsError
from .catalog import KNOWN_TOPICS
from .experiment import experiment
from .facts import snapshots


def main(argv=None):
    parser = argparse.ArgumentParser(description='独立知识判断与 V2 对照，默认仅预览。', allow_abbrev=False)
    parser.add_argument('--event', required=True, help='最新本地盘口的事件 ID')
    parser.add_argument('--book', required=True, help='平台 key，例如 fanduel')
    parser.add_argument('--market', required=True, choices=['total', 'spread'])
    parser.add_argument('--regular-season', action='store_true', required=True, help='已核实为 NBA 常规赛')
    parser.add_argument('--topic', action='append', choices=sorted(KNOWN_TOPICS), default=[])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--replay', action='store_true', help='只在本地按最新一批资料的完成时间回放')
    mode.add_argument('--run-model', action='store_true', help='向当前聊天模型发送草稿与事实，可能产生费用')
    args = parser.parse_args(argv)
    try:
        report = asyncio.run(experiment(snapshots(), args.event, args.book, args.market, tuple(args.topic),
                                        replay=args.replay, run=args.run_model))
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValidationError, ModelSettingsError, OSError, KeyError, TypeError, AttributeError, OverflowError):
        print('实验停止：快照、输入长度或配置不符合要求，未生成有效实验结论。', file=sys.stderr)
    except ValueError as exc:
        print(f'实验停止：{exc}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
