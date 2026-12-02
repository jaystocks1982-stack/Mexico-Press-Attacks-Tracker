import os, shutil, sys, traceback
# use a COPY of the real db so the test never touches real records
shutil.copy('C:/Tools/MexicoPressTracker/incidents.db', 'C:/tmp/mpt_casefile_test.db')
os.environ['MPT_DB_PATH'] = 'C:/tmp/mpt_casefile_test.db'
sys.path.insert(0, 'C:/Tools/MexicoPressTracker/src')
os.chdir('C:/Tools/MexicoPressTracker/src')
import app

errors = []
try:
    a = app.build_gui()
    a.update()
    import sqlite3
    con = sqlite3.connect('C:/tmp/mpt_casefile_test.db')
    victim = con.execute('select victim from incidents limit 1').fetchone()[0]
    print('victim:', victim)
    w = a.open_case_file_by_name(victim)
    for _ in range(20):
        a.update()
    print('case window exists:', w.winfo_exists())
    # exercise the EN|ES switch on the open dossier (apply_lang -> bio_preview label etc.)
    a.set_lang('es')
    for _ in range(10):
        a.update()
    a.set_lang('en')
    for _ in range(10):
        a.update()
    # theme toggle too
    a.toggle_theme()
    for _ in range(10):
        a.update()
    print('CASE FILE OPEN + LANG/THEME SWITCH OK')
    a.destroy()
except Exception:
    traceback.print_exc()
    sys.exit(1)
