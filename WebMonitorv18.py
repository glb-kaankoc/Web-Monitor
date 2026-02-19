more trace_monitor:v18.py
#!/usr/bin/env python3
import time
import sys
import os
import zipfile
import requests
import concurrent.futures
import uuid
import shutil
import argparse  # <--- YENI EKLENDI
from urllib.parse import urlparse
from selenium import webdriver
from selenium.webdriver.chrome.options import Options

# --- KRITİK ORTAM AYARLARI ---
os.environ['HOME'] = '/tmp'
os.environ['XDG_CACHE_HOME'] = '/tmp/.cache'

# --- KULLANICI AYARLARI ---
PROXY_FULL_URL = "http://USERNAME:PASSWORD@10.1.1.2:8080" 

MAX_WORKERS = 1

# --- YARDIMCI FONKSIYONLAR ---
def log_err(msg):
    sys.stderr.write(f"[LOG] {msg}\n")
    sys.stderr.flush()

def load_urls_from_file(filepath):
    """
    Dosyadan URL listesini okur.
    - Bos satirlari atlar.
    - # ile baslayan yorum satirlarini atlar.
    - Satir basi/sonu bosluklarini temizler.
    """
    urls = []
    try:
        with open(filepath, 'r') as f:
            for line in f:
                line = line.strip()
                # Bos degilse ve yorum satiri degilse ekle
                if line and not line.startswith('#'):
                    urls.append(line)
    except Exception as e:
        log_err(f"Dosya okuma hatasi ({filepath}): {e}")
        sys.exit(1) # Kritik hata, script durmali
    return urls

def parse_url_parts(url):
    try:
        parsed = urlparse(url)
        domain = parsed.netloc
        clean_domain = domain.replace(':', '_')
        path = parsed.path
        if not path: path = "/"
        return clean_domain, path
    except:
        return "unknown", "/"

def get_clean_full_url(url):
    try:
        return url.split('?')[0]
    except:
        return url

def clean_file_name(url):
    try:
        parsed = urlparse(url)
        filename = os.path.basename(parsed.path)
        if not filename: filename = "index"
        return filename.replace('"', "'")
    except:
        return "unknown"

# --- PROXY EKLENTISI ---
def create_proxy_auth_extension(proxy_url):
    try:
        unique_id = str(uuid.uuid4())
        plugin_path = f'/tmp/proxy_auth_{unique_id}.zip'
        parsed = urlparse(proxy_url)
        manifest_json = """
        {
            "version": "1.0.0",
            "manifest_version": 2,
            "name": "Chrome Proxy",
            "permissions": ["proxy", "tabs", "<all_urls>", "webRequest", "webRequestBlocking"],
            "background": {"scripts": ["background.js"]},
            "minimum_chrome_version":"22.0.0"
        }
        """
        background_js = """
        var config = {
                mode: "fixed_servers",
                rules: {
                  singleProxy: {scheme: "http", host: "%s", port: parseInt(%s)},
                  bypassList: ["localhost"]
                }
              };
        chrome.proxy.settings.set({value: config, scope: "regular"}, function() {});
        function callbackFn(details) {
            return {authCredentials: {username: "%s", password: "%s"}};
        }
        chrome.webRequest.onAuthRequired.addListener(callbackFn, {urls: ["<all_urls>"]}, ['blocking']);
        """ % (parsed.hostname, parsed.port, parsed.username, parsed.password)
        with zipfile.ZipFile(plugin_path, 'w') as zp:
            zp.writestr("manifest.json", manifest_json)
            zp.writestr("background.js", background_js)
        return plugin_path
    except:
        return None

# --- DRIVER AYARLARI ---
def get_driver(use_proxy, plugin_path=None):
    chrome_options = Options()
    if use_proxy and plugin_path:
        chrome_options.add_extension(plugin_path)
    else:
        chrome_options.add_argument("--no-proxy-server")
    
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--dns-result-order=ipv4first")
    chrome_options.add_argument("--ignore-certificate-errors")

    unique_profile = f"/tmp/chrome-profile-{uuid.uuid4()}"
    chrome_options.add_argument(f"--user-data-dir={unique_profile}")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option('useAutomationExtension', False)
    
    return webdriver.Chrome(options=chrome_options), unique_profile

# --- METRIK TOPLAMA ---
def measure_performance(driver, mode_tag, base_domain, cache_state, url):
    try:
        current_url = driver.current_url
        fin_domain, fin_path = parse_url_parts(current_url)
        clean_selenium_full = get_clean_full_url(current_url)

        nav = driver.execute_script("return window.performance.getEntriesByType('navigation')[0]")
        if nav:
            dns_time = nav['domainLookupEnd'] - nav['domainLookupStart']
            tcp_time = nav['connectEnd'] - nav['connectStart']
            ssl_time = 0
            if nav['secureConnectionStart'] > 0:
                ssl_time = nav['connectEnd'] - nav['secureConnectionStart']
            response_time = nav['responseEnd'] - nav['responseStart']
            ttfb = nav['responseStart'] - nav['startTime']
            dom_interactive = nav['domInteractive'] - nav['startTime']
            full_load = nav['loadEventEnd'] - nav['startTime']
            
            print(f'web_page_summary,connection_type={mode_tag},base_domain={base_domain},cache_state={cache_state} '
                  f'final_domain="{fin_domain}",'
                  f'final_uri="{fin_path}",'
                  f'full_url="{clean_selenium_full}",'
                  f'dns_lookup_ms={dns_time},'
                  f'tcp_connect_ms={tcp_time},'
                  f'ssl_handshake_ms={ssl_time},'
                  f'server_response_ms={response_time},'
                  f'ttfb_ms={ttfb},'
                  f'dom_interactive_ms={dom_interactive},'
                  f'full_load_ms={full_load}')
            
        resources = driver.execute_script("return window.performance.getEntriesByType('resource')")
        for res in resources:
            res_domain, res_path = parse_url_parts(res['name'])
            res_file = clean_file_name(res['name'])
            dur = res['duration'] if isinstance(res['duration'], (int, float)) else 0
            size = res.get('transferSize', 0)
            
            # Guncel etiket: final_domain
            print(f'web_asset_details,connection_type={mode_tag},base_domain={base_domain},cache_state={cache_state},resource_domain={res_domain} '
                  f'final_domain="{fin_domain}",'
                  f'file_name="{res_file}",'
                  f'full_uri="{res_path}",'
                  f'duration_ms={dur},'
                  f'size_bytes={size}i')
                  
    except Exception as e:
        log_err(f"Metric Error ({cache_state}): {e}")

# --- GOREV ISLEMCISI ---
def process_check(task):
    url, use_proxy = task
    mode_tag = "proxy" if use_proxy else "direct"
    base_domain, _ = parse_url_parts(url) 

    try:
        proxies = {"http": PROXY_FULL_URL, "https": PROXY_FULL_URL} if use_proxy else None
        requests.packages.urllib3.disable_warnings()
        resp = requests.get(url, proxies=proxies, verify=False, timeout=30, allow_redirects=True)
        
        hop = 1
        for r in resp.history:
            dur = r.elapsed.total_seconds() * 1000
            r_dom, r_uri = parse_url_parts(r.url)
            clean_full = get_clean_full_url(r.url)
            print(f'web_redirect_chain,connection_type={mode_tag},base_domain={base_domain} '
                  f'hop_order={hop}i,'
                  f'target_domain="{r_dom}",'
                  f'target_uri="{r_uri}",'
                  f'full_url="{clean_full}",'
                  f'status_code={r.status_code}i,'
                  f'duration_ms={dur}')
            hop += 1
        
        f_dom, f_uri = parse_url_parts(resp.url)
        clean_full_final = get_clean_full_url(resp.url)
        final_dur = resp.elapsed.total_seconds() * 1000
        print(f'web_redirect_chain,connection_type={mode_tag},base_domain={base_domain} '
              f'hop_order={hop}i,'
              f'target_domain="{f_dom}",'
              f'target_uri="{f_uri}",'
              f'full_url="{clean_full_final}",'
              f'status_code={resp.status_code}i,'
              f'duration_ms={final_dur}')
        
        selenium_target_url = resp.url 
    except Exception as e:
        log_err(f"Redirect Err: {e}")
        selenium_target_url = url 

    driver = None
    plugin_path = None
    user_data_dir = None
    try:
        if use_proxy:
            plugin_path = create_proxy_auth_extension(PROXY_FULL_URL)
        
        driver, user_data_dir = get_driver(use_proxy, plugin_path)
        driver.set_page_load_timeout(90)

        # Cold Start
        driver.get(selenium_target_url)
        time.sleep(5) 
        measure_performance(driver, mode_tag, base_domain, "cold", selenium_target_url)

        # Warm Start
        driver.get(selenium_target_url)
        time.sleep(3)
        measure_performance(driver, mode_tag, base_domain, "warm", selenium_target_url)

    except Exception as se:
        log_err(f"Selenium Err: {se}")
    finally:
        if driver:
            try: driver.quit()
            except: pass
        if plugin_path and os.path.exists(plugin_path):
            try: os.remove(plugin_path)
            except: pass
        if user_data_dir and os.path.exists(user_data_dir):
            try: shutil.rmtree(user_data_dir)
            except: pass
            
    sys.stdout.flush()

# --- MAIN BLOCK ---
if __name__ == "__main__":
    # 1. Argumanlari oku
    parser = argparse.ArgumentParser(description="Web Performance Monitor")
    parser.add_argument("--file", required=True, help="Path to the URL list txt file")
    args = parser.parse_args()

    # 2. Dosyadan URL'leri yukle
    target_urls = load_urls_from_file(args.file)

    if not target_urls:
        log_err("URL listesi bos! Lutfen dosyayi kontrol edin.")
        sys.exit(1)

    # 3. Gorevleri olustur
    tasks = []
    for url in target_urls:
        tasks.append((url, True))  # Proxy
        tasks.append((url, False)) # Direct
    
    # 4. Havuzu baslat
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        executor.map(process_check, tasks)