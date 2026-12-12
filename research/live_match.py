"""Install the economy review at the existing native V5.2 controller's observation boundary."""
import os
from pathlib import Path
import sys
from live_economy import EconomyReview
from live_wake import WakeReview
from live_window import LiveWindow, ARMS as LIVE_WINDOW_ARMS
from queue_window import WindowReview, ARMS as WINDOW_ARMS, OUT as WINDOW_OUT, prepare_map, read
from commit_window import CommitReview, ARMS as COMMIT_ARMS
from field_slot import ARMS, LOCAL, FieldReview

def main():
    root = Path(os.environ['OPENRA_RESEARCH_ROOT']).resolve()
    path = root/'scripts/red_alert/run_research_game.py'
    src = path.read_text(encoding="utf8")
    edits = {
        "ROOT = Path(__file__).resolve().parents[2]": "ROOT = base_root",
        "allowed = (ROOT / 'artifacts/red_alert').resolve()": "allowed = study_dir",
        "    args = parser.parse_args()": "    parser.add_argument('--economic-arm', choices=('Shared','Join','Resident','Fixed','Event','Authored')+field_arms+commit_arms+window_arms+live_window_arms, required=True)\n    args = parser.parse_args()",
        "    handles = []": "    review = (LiveWindow if args.economic_arm in live_window_arms else WindowReview if args.economic_arm in window_arms else CommitReview if args.economic_arm in commit_arms else FieldReview if args.economic_arm in field_arms else WakeReview if args.economic_arm in ('Fixed','Event','Authored') else EconomyReview)(out,args.economic_arm)\n    report['live_economic_role_arm']=args.economic_arm\n    handles = []",
        "                    commands = coordinator.tick(obs, bridge.pb, elapsed)": "                    if review.arm != 'Resident': review.step(obs, coordinator)\n                    commands = coordinator.tick(obs, bridge.pb, elapsed)",
        "\n        coordinator.finish()": "\n        report['online_economy']=review.close()\n        coordinator.finish()",
    }
    edits["        command = ['dotnet'"] = "        if args.economic_arm in window_arms:\n            case=next(c for c in read(window_out/'registration.json')['cases'] if c['seed']==args.seed)\n            args.map=prepare_map(support,engine,case)\n        command = ['dotnet'"
    for old,new in edits.items():
        if src.count(old)!=1:
            raise ValueError(old)
        src = src.replace(old,new)
    ns = dict(__name__='native_match',__file__=str(path),base_root=root,
              study_dir=Path(__file__).resolve().parents[1]/'live-llm',
              LiveWindow=LiveWindow,live_window_arms=LIVE_WINDOW_ARMS,WindowReview=WindowReview,window_arms=WINDOW_ARMS,window_out=WINDOW_OUT,prepare_map=prepare_map,read=read,EconomyReview=EconomyReview, WakeReview=WakeReview, CommitReview=CommitReview, commit_arms=COMMIT_ARMS, FieldReview=FieldReview, field_arms=ARMS+LOCAL+("State","StateLookup"))
    exec(compile(src,str(path),'exec'),ns)
    return ns['main']()
if __name__=='__main__':sys.exit(main())




