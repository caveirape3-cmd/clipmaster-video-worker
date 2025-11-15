#!/usr/bin/env python3
"""
ClipMaster IA - Video Download Worker
Baixa vídeos usando yt-dlp e faz upload para Supabase Storage
"""

from flask import Flask, request, jsonify
from flask_cors import CORS
import yt_dlp
import os
import tempfile
import logging
from supabase import create_client, Client
from typing import Dict, Any
import traceback

# Configurar logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)  # Permitir CORS para edge functions

# Configuração Supabase
SUPABASE_URL = os.getenv('SUPABASE_URL')
SUPABASE_SERVICE_ROLE_KEY = os.getenv('SUPABASE_SERVICE_ROLE_KEY')

if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
    raise ValueError("SUPABASE_URL e SUPABASE_SERVICE_ROLE_KEY são obrigatórios")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)

# Plataformas suportadas
SUPPORTED_PLATFORMS = [
    'youtube.com', 'youtu.be',  # YouTube
    'tiktok.com',               # TikTok
    'instagram.com',            # Instagram
    'vimeo.com',                # Vimeo
]


def is_supported_url(url: str) -> bool:
    """Verifica se a URL é de uma plataforma suportada"""
    return any(platform in url.lower() for platform in SUPPORTED_PLATFORMS)


def download_video(video_url: str) -> Dict[str, Any]:
    """
    Baixa vídeo usando yt-dlp e retorna caminho + metadados
    
    Args:
        video_url: URL do vídeo
        
    Returns:
        Dict com: filepath, title, duration, thumbnail, filesize
    """
    temp_dir = tempfile.gettempdir()
    
    # Configuração yt-dlp
    ydl_opts = {
        'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
        'outtmpl': os.path.join(temp_dir, '%(id)s.%(ext)s'),
        'merge_output_format': 'mp4',
        'quiet': False,
        'no_warnings': False,
        'restrictfilenames': True,  # Evita caracteres especiais
        'ignoreerrors': False,
        # Limites de tamanho (500MB)
        'max_filesize': 500 * 1024 * 1024,
        # Timeout
        'socket_timeout': 60,
        # Headers para evitar bloqueios
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        }
    }
    
    logger.info(f"Iniciando download: {video_url}")
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            # Extrair informações e baixar
            info = ydl.extract_info(video_url, download=True)
            filename = ydl.prepare_filename(info)
            
            # Extrair metadados
            metadata = {
                'filepath': filename,
                'title': info.get('title', 'Untitled'),
                'duration': info.get('duration', 0),
                'thumbnail': info.get('thumbnail', ''),
                'filesize': os.path.getsize(filename) if os.path.exists(filename) else 0,
                'format': info.get('ext', 'mp4'),
                'uploader': info.get('uploader', ''),
                'upload_date': info.get('upload_date', ''),
            }
            
            logger.info(f"Download concluído: {metadata['title']} ({metadata['filesize']} bytes)")
            return metadata
            
    except Exception as e:
        logger.error(f"Erro no download: {str(e)}")
        logger.error(traceback.format_exc())
        raise


def upload_to_supabase(filepath: str, filename: str) -> str:
    """
    Faz upload do vídeo para Supabase Storage
    
    Args:
        filepath: Caminho local do arquivo
        filename: Nome do arquivo no storage
        
    Returns:
        Caminho do arquivo no storage
    """
    logger.info(f"Iniciando upload para Supabase: {filename}")
    
    try:
        with open(filepath, 'rb') as f:
            file_data = f.read()
        
        storage_path = f"downloads/{filename}"
        
        # Upload para bucket 'videos'
        response = supabase.storage.from_('videos').upload(
            storage_path,
            file_data,
            {'content-type': 'video/mp4', 'cache-control': '3600'}
        )
        
        logger.info(f"Upload concluído: {storage_path}")
        return storage_path
        
    except Exception as e:
        logger.error(f"Erro no upload: {str(e)}")
        logger.error(traceback.format_exc())
        raise


@app.route('/health', methods=['GET'])
def health_check():
    """Endpoint de health check"""
    return jsonify({
        'status': 'healthy',
        'service': 'clipmaster-video-worker',
        'version': '1.0.0'
    }), 200


@app.route('/download', methods=['POST'])
def download_endpoint():
    """
    Endpoint principal para download de vídeos
    
    POST /download
    Body: {"url": "https://youtube.com/watch?v=..."}
    
    Returns: {
        "success": true,
        "storage_path": "downloads/video.mp4",
        "metadata": {...}
    }
    """
    try:
        # Validar request
        data = request.json
        if not data or 'url' not in data:
            return jsonify({
                'success': False,
                'error': 'Campo "url" é obrigatório'
            }), 400
        
        video_url = data['url'].strip()
        
        # Validar URL
        if not video_url.startswith(('http://', 'https://')):
            return jsonify({
                'success': False,
                'error': 'URL inválida. Deve começar com http:// ou https://'
            }), 400
        
        # Verificar plataforma suportada
        if not is_supported_url(video_url):
            return jsonify({
                'success': False,
                'error': f'Plataforma não suportada. Suportamos: {", ".join(SUPPORTED_PLATFORMS)}'
            }), 400
        
        # Baixar vídeo
        logger.info(f"Processando requisição: {video_url}")
        metadata = download_video(video_url)
        
        # Upload para Supabase
        filename = f"{metadata['title'][:50].replace(' ', '_')}.{metadata['format']}"
        storage_path = upload_to_supabase(metadata['filepath'], filename)
        
        # Limpar arquivo temporário
        try:
            os.remove(metadata['filepath'])
            logger.info(f"Arquivo temporário removido: {metadata['filepath']}")
        except Exception as e:
            logger.warning(f"Erro ao remover arquivo temporário: {str(e)}")
        
        # Retornar sucesso
        return jsonify({
            'success': True,
            'storage_path': storage_path,
            'metadata': {
                'title': metadata['title'],
                'duration': metadata['duration'],
                'thumbnail': metadata['thumbnail'],
                'filesize': metadata['filesize'],
                'uploader': metadata['uploader'],
                'upload_date': metadata['upload_date'],
            }
        }), 200
        
    except yt_dlp.utils.DownloadError as e:
        logger.error(f"Erro de download: {str(e)}")
        return jsonify({
            'success': False,
            'error': 'Erro ao baixar vídeo. Verifique se o vídeo é público e a URL está correta.',
            'details': str(e)
        }), 400
        
    except Exception as e:
        logger.error(f"Erro interno: {str(e)}")
        logger.error(traceback.format_exc())
        return jsonify({
            'success': False,
            'error': 'Erro interno do servidor',
            'details': str(e)
        }), 500


@app.route('/', methods=['GET'])
def index():
    """Página inicial com documentação"""
    return jsonify({
        'service': 'ClipMaster IA - Video Download Worker',
        'version': '1.0.0',
        'endpoints': {
            'GET /': 'Esta página',
            'GET /health': 'Health check',
            'POST /download': 'Download de vídeos (requer JSON body com "url")'
        },
        'supported_platforms': SUPPORTED_PLATFORMS,
        'docs': 'https://github.com/seu-usuario/clipmaster-worker'
    }), 200


if __name__ == '__main__':
    port = int(os.getenv('PORT', 8080))
    logger.info(f"Iniciando ClipMaster Video Worker na porta {port}")
    logger.info(f"Supabase URL: {SUPABASE_URL}")
    app.run(host='0.0.0.0', port=port, debug=False)
