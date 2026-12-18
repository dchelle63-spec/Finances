C:\Users\dchelle\AppData\Local\Python\bin\python -m pip install -r requirements.txt
rem python scripts\import_universe.py
rem python scripts\channels.py --tickers AI.PA,EDEN.PA
git pull
mkdir data
rem python scripts\import_watchlists.py --dir watchListImport --validate
rem streamlit run app\app.py
C:\Users\dchelle\AppData\Local\Python\bin\python scripts/fetch_pea_universe.py   
C:\Users\dchelle\AppData\Local\Python\bin\python -m streamlit run app\app.py
pause