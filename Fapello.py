import os
import re
import sys

# Force XCB platform on Linux to avoid Wayland issues
if sys.platform.startswith('linux') and 'QT_QPA_PLATFORM' not in os.environ:
    os.environ['QT_QPA_PLATFORM'] = 'xcb'


if getattr(sys, 'frozen', False):
    base_path = os.path.dirname(sys.executable)
else:
    base_path = os.path.dirname(os.path.abspath(__file__))

os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(base_path, "playwright")


import asyncio
import aiohttp
import aiofiles
from PyQt5.QtWidgets import QApplication, QMainWindow, QFileDialog, QMessageBox
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtGui import QIcon
from playwright.async_api import async_playwright
from urllib.parse import urljoin
from DownloaderUI import Ui_MainWindow  # Import the generated UI

class DownloadThread(QThread):
    update_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int, int)  # Sayfa ilerlemesi
    file_progress_signal = pyqtSignal(int, int, str)  # Dosya indirme ilerlemesi: (current, total, filename)
    finished_signal = pyqtSignal()
    invalid_content_signal = pyqtSignal(str, str)  # For invalid content: (url, reason)
    
    MODE_SADECE_RESIMLER = 1
    MODE_SADECE_VIDEOLAR = 2
    MODE_HEPSI = 3

    def __init__(self, base_url, profile, page_range, output_folder, download_mode):
        super().__init__()
        self.base_url = base_url
        self.profile = profile
        self.page_range = page_range
        self.output_folder = output_folder
        self.download_mode = download_mode
        self.running = True
        self.session = None

    def durdur(self):
        self.running = False
        if self.session:
            asyncio.create_task(self.session.close())

    async def setup_session(self):
        """aiohttp session oluştur"""
        # Set timeout: 30 minutes total, 60s for connection
        timeout = aiohttp.ClientTimeout(total=1800, connect=60)
        self.session = aiohttp.ClientSession(
            timeout=timeout,
            headers={
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
                'Referer': self.base_url,
                'Accept-Language': 'tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7'
            }
        )

    async def indir_medya_aiohttp(self, url, dosya_adi, video_mu=False):
        """aiohttp ile dosya indirme (daha hızlı ve stabil)"""
        try:
            if not self.session:
                await self.setup_session()

            async with self.session.get(url) as response:
                if response.status != 200:
                    self.invalid_content_signal.emit(url, f"HTTP error: {response.status}")
                    return False

                content_type = response.headers.get('Content-Type', '')
                
                # Validate content type
                # Validate content type
                # Updated to allow application/octet-stream for videos as many servers use this
                if video_mu and 'video' not in content_type and 'application/octet-stream' not in content_type:
                    self.invalid_content_signal.emit(url, f"Beklenen video içeriği bulunamadı (Content-Type: {content_type})")
                    return False
                elif not video_mu and 'image' not in content_type:
                    self.invalid_content_signal.emit(url, f"Beklenen resim içeriği bulunamadı (Content-Type: {content_type})")
                    return False

                # Determine file extension
                clean_url = url.split('?')[0]
                if 'image' in content_type:
                    ext = '.jpg' if 'jpeg' in content_type else '.png'
                elif 'video' in content_type:
                    ext = '.mp4'
                else:
                    # Fallback for unknown content types or octet-stream
                    ext = os.path.splitext(clean_url)[1]
                    if not ext:
                        ext = '.mp4' if video_mu else '.jpg'
                
                dosya_adi = os.path.splitext(dosya_adi)[0] + ext
                dosya_yolu = os.path.join(self.output_folder, dosya_adi)

                total_size = int(response.headers.get('Content-Length', 0))
                downloaded = 0

                # Dosyayı chunk'lar halinde yaz
                async with aiofiles.open(dosya_yolu, 'wb') as f:
                    async for chunk in response.content.iter_chunked(1024 * 512):  # 512KB chunks
                        if not self.running:
                            return False
                        
                        await f.write(chunk)
                        downloaded += len(chunk)
                        
                        # Progress güncelleme
                        if total_size > 0:
                            self.file_progress_signal.emit(downloaded, total_size, dosya_adi)
                        
                        # UI'nin güncellenmesi için küçük bir bekleme
                        await asyncio.sleep(0.001)

                # Final progress update
                if total_size > 0:
                    self.file_progress_signal.emit(total_size, total_size, dosya_adi)

                # Boyut kontrolü
                file_size = os.path.getsize(dosya_yolu)
                if not video_mu and file_size < 51200:  # 50KB threshold for images
                    os.remove(dosya_yolu)
                    return False
                
                if video_mu and file_size < 102400:  # 100KB threshold for videos
                    os.remove(dosya_yolu)
                    self.invalid_content_signal.emit(url, f"Geçersiz video (çok küçük boyut: {file_size} bytes)")
                    return False

                return True

        except Exception as hata:
            self.invalid_content_signal.emit(url, f"İndirme hatası: {str(hata)}")
            return False

    async def tarama_ve_bulma(self, page, url, download_mode):
        """Sayfadaki medyaları tarar ve bulur"""
        indirilen_adet = 0

        try:
            await page.goto(url, timeout=180000)
            await page.wait_for_load_state('domcontentloaded')
            await asyncio.sleep(2)  # İçeriğin yüklenmesi için bekle

            if download_mode in [self.MODE_SADECE_RESIMLER, self.MODE_HEPSI]:
                resimler = await page.eval_on_selector_all('img', '''elements => 
                    elements.map(img => ({
                        src: img.src || img.getAttribute('data-src'),
                        alt: img.alt || '',
                        width: img.naturalWidth || img.width,
                        height: img.naturalHeight || img.height
                    })).filter(item => item.src && item.width > 300 && item.height > 300)
                ''')
                
                for idx, resim in enumerate(resimler):
                    if not self.running:
                        break

                    resim_url = urljoin(url, resim['src'])
                    if not resim_url:
                        continue
                        
                    # Skip small resolution images
                    if resim['width'] <= 300 or resim['height'] <= 300:
                        continue
                        
                    dosya_adi = f"{self.profile}_p{url.split('/')[-2]}_img{idx+1}_{os.path.basename(resim_url).split('?')[0]}"
                    
                    if await self.indir_medya_aiohttp(resim_url, dosya_adi):
                        indirilen_adet += 1
                        self.update_signal.emit(f"  Resim indirildi: {dosya_adi}")

            if download_mode in [self.MODE_SADECE_VIDEOLAR, self.MODE_HEPSI]:
                # Video elementlerini bul
                videolar = await page.eval_on_selector_all('video', '''elements => 
                    elements.map(video => ({
                        src: video.src || (video.querySelector('source') ? video.querySelector('source').src : ''),
                        poster: video.poster || '',
                        type: 'video'
                    })).filter(item => item.src)
                ''')
                
                # Video linklerini bul
                video_links = await page.eval_on_selector_all('a[href*=".mp4"], a[href*=".webm"], a[href*=".mov"], a[href*=".avi"]', '''elements => 
                    elements.map(a => ({
                        src: a.href,
                        type: 'link'
                    }))
                ''')
                
                all_videos = videolar + video_links
                
                for idx, video in enumerate(all_videos):
                    if not self.running:
                        break

                    video_url = urljoin(url, video['src'])
                    if not video_url or not any(ext in video_url.lower() for ext in ['.mp4', '.webm', '.mov', '.avi']):
                        continue
                        
                    dosya_adi = f"{self.profile}_p{url.split('/')[-2]}_vid{idx+1}_{os.path.basename(video_url).split('?')[0]}"
                    
                    if await self.indir_medya_aiohttp(video_url, dosya_adi, video_mu=True):
                        indirilen_adet += 1
                        self.update_signal.emit(f"  Video indirildi: {dosya_adi}")

        except Exception as sayfa_hata:
            self.update_signal.emit(f"  Sayfa hatası: {str(sayfa_hata)}")
        
        return indirilen_adet

    async def run_async(self):
        try:
            if not os.path.exists(self.output_folder):
                os.makedirs(self.output_folder)

            baslangic, bitis = map(int, self.page_range.split('-'))
            toplam_sayfa = bitis - baslangic + 1
            mevcut_sayfa = 0
            toplam_indirilen = 0

            # aiohttp session başlat
            await self.setup_session()

            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                context = await browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36",
                    viewport={'width': 1920, 'height': 1080},
                    java_script_enabled=True
                )
                page = await context.new_page()

                for sayfa in range(baslangic, bitis + 1):
                    if not self.running:
                        break

                    url = f"{self.base_url}/{self.profile}/{sayfa}/"
                    self.update_signal.emit(f"Sayfa taranıyor: {url}")
                    mevcut_sayfa += 1
                    self.progress_signal.emit(mevcut_sayfa, toplam_sayfa)

                    try:
                        indirilen = await self.tarama_ve_bulma(page, url, self.download_mode)
                        toplam_indirilen += indirilen
                        
                    except Exception as sayfa_hata:
                        self.update_signal.emit(f"  Sayfa {sayfa} hatası: {str(sayfa_hata)}")

                await browser.close()

            # Session'ı kapat
            if self.session:
                await self.session.close()

            self.update_signal.emit(f"\nİşlem tamamlandı! Toplam {toplam_indirilen} medya indirildi.")
        except Exception as genel_hata:
            self.update_signal.emit(f"\nKritik hata: {str(genel_hata)}")
        finally:
            self.finished_signal.emit()

    def run(self):
        asyncio.run(self.run_async())

class FapelloIndiriciUygulamasi(QMainWindow, Ui_MainWindow):
    def __init__(self):
        super().__init__()
        self.setupUi(self)

        # Add missing UI elements programmatically
        from PyQt5.QtWidgets import QLabel, QProgressBar
        self.fileProgressLabel = QLabel(self.centralwidget)
        self.fileProgressLabel.setObjectName("fileProgressLabel")
        self.verticalLayout.insertWidget(self.verticalLayout.indexOf(self.logOutput), self.fileProgressLabel) # Insert before log
        
        self.fileProgressBar = QProgressBar(self.centralwidget)
        self.fileProgressBar.setObjectName("fileProgressBar")
        self.fileProgressBar.setProperty("value", 0)
        self.verticalLayout.insertWidget(self.verticalLayout.indexOf(self.logOutput), self.fileProgressBar) # Insert before log
        
        self.siteCombo.addItem("Fapello (https://fapello.com/)", "https://fapello.com")
        
        self.siteCombo.addItem("Fapello 2 (https://fapello.su/)", "https://fapello.su")
        self.browseBtn.clicked.connect(self.klasor_sec)
        self.downloadBtn.clicked.connect(self.indirmeyi_baslat)
        self.stopBtn.clicked.connect(self.indirmeyi_durdur)
        
        self.mode_group = {
            self.radioImages: DownloadThread.MODE_SADECE_RESIMLER,
            self.radioVideos: DownloadThread.MODE_SADECE_VIDEOLAR,
            self.radioBoth: DownloadThread.MODE_HEPSI
        }
        
        self.fileProgressBar.setVisible(False)
        self.fileProgressLabel.setText("")
        
        try:
            self.setWindowIcon(QIcon('icon.ico'))
        except:
            pass

    def klasor_sec(self):
        klasor = QFileDialog.getExistingDirectory(self, "Klasör Seç")
        if klasor:
            self.folderInput.setText(klasor)
            
    def girdileri_kontrol_et(self):
        if not self.profileInput.text().strip():
            QMessageBox.warning(self, "Uyarı", "Lütfen bir profil adı girin!")
            return False
            
        if not re.match(r'^\d+-\d+$', self.rangeInput.text().strip()):
            QMessageBox.warning(self, "Uyarı", "Geçersiz sayfa aralığı formatı! Örnek: 1-10")
            return False
            
        if not self.folderInput.text().strip():
            QMessageBox.warning(self, "Uyarı", "Lütfen bir kayıt klasörü seçin!")
            return False
            
        return True
            
    def indirmeyi_baslat(self):
        if not self.girdileri_kontrol_et():
            return
            
        if hasattr(self, 'indirme_thread') and self.indirme_thread and self.indirme_thread.isRunning():
            QMessageBox.warning(self, "Uyarı", "Zaten bir indirme işlemi devam ediyor!")
            return
            
        site_url = self.siteCombo.currentData()
        profil = self.profileInput.text().strip()
        sayfa_araligi = self.rangeInput.text().strip()
        klasor = self.folderInput.text().strip()
        
        download_mode = next((mode for radio, mode in self.mode_group.items() if radio.isChecked()), DownloadThread.MODE_SADECE_RESIMLER)
        
        self.downloadBtn.setEnabled(False)
        self.stopBtn.setEnabled(True)
        self.logOutput.clear()
        self.progressBar.setValue(0)
        self.fileProgressBar.setVisible(True)
        
        self.indirme_thread = DownloadThread(site_url, profil, sayfa_araligi, klasor, download_mode)
        self.indirme_thread.update_signal.connect(self.log_guncelle)
        self.indirme_thread.progress_signal.connect(self.ilerleme_guncelle)
        self.indirme_thread.file_progress_signal.connect(self.dosya_ilerleme_guncelle)
        self.indirme_thread.finished_signal.connect(self.indirme_tamamlandi)
        self.indirme_thread.invalid_content_signal.connect(self.gecersiz_icerik_log)
        self.indirme_thread.start()
        
    def gecersiz_icerik_log(self, url, reason):
        if "çok küçük boyut" in reason and ("logo" in url.lower() or "icon" in url.lower() or "assets" in url.lower()):
            return
        self.logOutput.append(f"  GEÇERSİZ İÇERİK: {os.path.basename(url)} - Sebep: {reason}")
        
    def indirmeyi_durdur(self):
        if hasattr(self, 'indirme_thread') and self.indirme_thread and self.indirme_thread.isRunning():
            self.indirme_thread.durdur()
            self.indirme_thread.wait()
            self.log_guncelle("İndirme işlemi kullanıcı tarafından durduruldu!")
            
    def log_guncelle(self, mesaj):
        self.logOutput.append(mesaj)
        
    def ilerleme_guncelle(self, mevcut, toplam):
        self.progressBar.setMaximum(toplam)
        self.progressBar.setValue(mevcut)
        self.progressLabel.setText(f"Sayfa: {mevcut}/{toplam} (%{int(mevcut/toplam*100)})")
        
    def dosya_ilerleme_guncelle(self, mevcut, toplam, dosya_adi):
        self.fileProgressBar.setMaximum(toplam)
        self.fileProgressBar.setValue(mevcut)
        
        mevcut_mb = mevcut / (1024 * 1024)
        toplam_mb = toplam / (1024 * 1024)
        
        if toplam_mb > 1:
            boyut_text = f"{mevcut_mb:.1f}MB / {toplam_mb:.1f}MB"
        else:
            boyut_text = f"{mevcut/1024:.0f}KB / {toplam/1024:.0f}KB"
            
        self.fileProgressLabel.setText(f"{os.path.basename(dosya_adi)} - {boyut_text} (%{int(mevcut/toplam*100)})")
        
    def indirme_tamamlandi(self):
        self.downloadBtn.setEnabled(True)
        self.stopBtn.setEnabled(False)
        self.fileProgressBar.setVisible(False)
        self.fileProgressLabel.setText("İndirme tamamlandı!")
        self.indirme_thread = None

if __name__ == "__main__":
    uygulama = QApplication(sys.argv)
    
    try:
        import asyncio
        from playwright.async_api import async_playwright
        async def test_playwright():
            async with async_playwright() as p:
                pass
        asyncio.run(test_playwright())
    except Exception as e:
        QMessageBox.critical(None, "Hata", f"Playwright kurulu değil. Lütfen şu komutu çalıştırın:\npip install playwright && playwright install")
        sys.exit(1)
    
    pencere = FapelloIndiriciUygulamasi()
    pencere.show()
    sys.exit(uygulama.exec_())
