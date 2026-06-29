$env:PYTHONUNBUFFERED='1'
$env:AMAP_POI_58_OUTPUT='output/58_poi_output.xlsx'
$env:SCRAPE_58_HEADED='1'
$env:SCRAPE_58_MANUAL_LOGIN='1'
$env:SCRAPE_58_MANUAL_CAPTCHA='1'
$env:SCRAPE_58_MANUAL_WAIT_MS='240000'

python main_stream_by_poi.py
