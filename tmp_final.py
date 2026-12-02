import sqlite3, os, subprocess
c = sqlite3.connect('C:/Tools/MexicoPressTracker/incidents.db')
print('records:', c.execute('select count(*) from incidents').fetchone()[0])
cols = [r[1] for r in c.execute('PRAGMA table_info(incidents)')]
print('cache cols:', [x for x in cols if x.startswith(('notes_', 'perp_'))])
print('translation_cache table:', c.execute("select count(*) from sqlite_master where name='translation_cache'").fetchone()[0])
print('top level:', sorted(os.listdir('C:/Tools/MexicoPressTracker')))
print('argos_models:', sorted(os.listdir('C:/Tools/MexicoPressTracker/argos_models')))
print('argos_data minisbd:', sorted(os.listdir('C:/Tools/MexicoPressTracker/argos_data/argos-translate/minisbd')))
print('debug file present:', os.path.exists('C:/Tools/MexicoPressTracker/argos_debug.txt'))
r = subprocess.run(['git', '-C', 'C:/Tools/MexicoPressTracker/src', 'status', '--short'], capture_output=True, text=True)
print('git status:', r.stdout or '(clean)')
r = subprocess.run(['git', '-C', 'C:/Tools/MexicoPressTracker/src', 'log', '--oneline', '-3'], capture_output=True, text=True)
print(r.stdout)
