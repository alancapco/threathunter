"""Explicit local entrypoints; API can never bind a non-loopback address here."""
import argparse,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))

def main():
    parser=argparse.ArgumentParser();parser.add_argument('component',choices=['api','worker','drain','contracts']);args=parser.parse_args()
    if args.component=='api':
        import uvicorn
        uvicorn.run('app.main:create_app',factory=True,host='127.0.0.1',port=8088,access_log=False)
    elif args.component in ('worker','drain'):
        from app.worker import main as worker_main
        sys.argv=[sys.argv[0]]+(['--drain'] if args.component=='drain' else [])
        worker_main()
    else:
        import runpy
        runpy.run_path(str(Path(__file__).parent/'export_contracts.py'),run_name='__main__')
if __name__=='__main__':main()
