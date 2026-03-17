from django.core.management.base import BaseCommand
from topics.models import Topic
from topics.ai_utils import get_embedding
import json
import time

class Command(BaseCommand):
    help = '為數據庫中缺失向量的歷史話題補充 OpenAI 向量數據'

    def handle(self, *args, **kwargs):
        # 找出所有沒有向量數據的話題
        topics_to_update = Topic.objects.filter(embedding_json__isnull=True) | Topic.objects.filter(embedding_json='')
        total = topics_to_update.count()
        
        if total == 0:
            self.stdout.write(self.style.SUCCESS("🎉 所有話題都已經具備向量數據，無需更新！"))
            return

        self.stdout.write(f"🔍 找到 {total} 個缺失向量的老話題，開始調用 OpenAI 進行補充...")
        
        success_count = 0
        for i, topic in enumerate(topics_to_update, 1):
            self.stdout.write(f"[{i}/{total}] 正在處理: {topic.title[:30]}...")
            try:
                embedding = get_embedding(topic.title)
                if embedding:
                    topic.embedding_json = json.dumps(embedding)
                    topic.save()
                    success_count += 1
                # 稍微暫停一下，防止觸發 API 頻率限制
                time.sleep(0.5)
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"❌ 處理失敗: {e}"))

        self.stdout.write(self.style.SUCCESS(f"✅ 更新完成！成功為 {success_count} 個話題補充了向量數據。你的查重系統現在已經擁有完整的歷史記憶！"))