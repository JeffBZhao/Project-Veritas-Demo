import json
from django.core.management.base import BaseCommand
from django.db.models import Sum, F, Q
from django.db.models.functions import Coalesce
from topics.models import Topic, WormholeLink
from topics.ai_utils import cosine_similarity

class Command(BaseCommand):
    help = '尋找高熱度跨語言共鳴議題 (Wormholes)'

    def handle(self, *args, **kwargs):
        self.stdout.write("🌌 開始掃描平行宇宙，尋找跨語言共鳴...")
        
        # ⚠️ 開發測試階段，我們先把熱度門檻設為 0 (只要有向量就能比對)
        HEAT_THRESHOLD = 50 
        SIMILARITY_THRESHOLD = 0.85 # 相似度大於 85% 判定為共鳴
        
        # --- Debug 診斷區塊 ---
        all_topics_count = Topic.objects.count()
        zh_count = Topic.objects.filter(language='zh-hant').count()
        en_count = Topic.objects.filter(language='en').count()
        active_count = Topic.objects.filter(status__in=['ACTIVE', 'FROZEN']).count()
        emb_count = Topic.objects.exclude(embedding_json__isnull=True).exclude(embedding_json='').count()
        
        self.stdout.write(self.style.WARNING(f"📊 [資料庫現狀] 總話題數: {all_topics_count} | 繁中: {zh_count} | 英文: {en_count} | 活躍/凍結: {active_count} | 帶有向量: {emb_count}"))
        # ----------------------

        # 1. 撈出所有活躍/凍結的議題，並計算熱度
        topics = Topic.objects.filter(status__in=['ACTIVE', 'FROZEN']).annotate(
            args_support=Coalesce(Sum('incoming_links__source__upvotes', filter=Q(incoming_links__relation_type='SUPPORT')), 0),
            args_oppose=Coalesce(Sum('incoming_links__source__upvotes', filter=Q(incoming_links__relation_type='OPPOSE')), 0),
            heat=F('args_support') + F('args_oppose')
        ).filter(heat__gte=HEAT_THRESHOLD).exclude(embedding_json__isnull=True).exclude(embedding_json='')
        
        # 2. 按語言分類
        zh_topics = [t for t in topics if t.language == 'zh-hant']
        en_topics = [t for t in topics if t.language == 'en']
        
        if not zh_topics or not en_topics:
            self.stdout.write(self.style.ERROR("⚠️ 掃描中斷：未能同時找到中英文的【有效主議題】。"))
            self.stdout.write(f"   目前過濾出的候選名單 -> 中文有效: {len(zh_topics)} 個 | 英文有效: {len(en_topics)} 個")
            self.stdout.write("   💡 提示：請確保你在中、英文介面下，各發布過至少一篇「被 AI 判定合規且升級為主議題」的話題，且必須帶有向量數據。")
            return
            
        self.stdout.write(f"🔍 找到 {len(zh_topics)} 個中文有效議題，{len(en_topics)} 個英文有效議題。開始交叉向量比對...")
        
        wormhole_count = 0
        
        # 3. 雙層迴圈進行矩陣比對
        for zh_t in zh_topics:
            try:
                zh_emb = json.loads(zh_t.embedding_json)
            except: continue
                
            for en_t in en_topics:
                try:
                    en_emb = json.loads(en_t.embedding_json)
                except: continue
                
                sim = cosine_similarity(zh_emb, en_emb)
                
                if sim >= SIMILARITY_THRESHOLD:
                    # 4. 建立蟲洞連結 (使用 update_or_create 避免重複建立)
                    link, created = WormholeLink.objects.update_or_create(
                        topic_a=zh_t, 
                        topic_b=en_t, 
                        defaults={'similarity_score': round(sim * 100, 1)}
                    )
                    if created:
                        self.stdout.write(self.style.SUCCESS(f"✨ 發現新蟲洞！相似度 {round(sim*100, 1)}%"))
                        self.stdout.write(f"   ZH: {zh_t.title[:30]}...")
                        self.stdout.write(f"   EN: {en_t.title[:30]}...")
                        wormhole_count += 1
                        
        self.stdout.write(self.style.SUCCESS(f"🚀 掃描完成！本次共建立 {wormhole_count} 個新蟲洞。"))