import random
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from topics.models import UserProfile, Topic, Relation, VoteRecord, MotionRecord, JuryTrial

class Command(BaseCommand):
    help = '為 Veritas 批量生成測試數據 (用戶、話題、點讚、法庭案件)'

    def handle(self, *args, **kwargs):
        self.stdout.write("開始清理舊的測試數據...")
        # 為了防止重複運行導致名字衝突，我們先清理之前生成的測試用戶 (以 test_user_ 開頭)
        User.objects.filter(username__startswith='test_user_').delete()

        self.stdout.write("1. 正在創建 20 個測試用戶...")
        profiles = []
        for i in range(1, 21):
            username = f'test_user_{i:02d}'
            user = User.objects.create_user(username=username)
            
            # 隨機分配信譽分 (20 到 95 之間)，以測試風雲榜和權限降級
            reputation = round(random.uniform(20.0, 95.0), 1)
            
            profile = UserProfile.objects.create(
                user=user, 
                display_id=f"Citizen_{i:02d}", 
                reputation=reputation,
                daily_ap=random.randint(5, 20)
            )
            profiles.append(profile)

        # 挑選出信譽大於 60 的陪審員候選人
        jurors = [p for p in profiles if p.reputation >= 60]

        self.stdout.write("2. 正在創建主話題...")
        topics_data = [
            "人工智能將在五年內取代 50% 的基礎編程工作",
            "普遍基本收入 (UBI) 是應對 AI 失業潮的唯一解藥",
            "為了環保，政府應當全面禁止燃油車的生產",
            "遠程辦公會導致企業創新能力和團隊凝聚力下降",
            "社交媒體算法正在摧毀現代人的深度思考能力"
        ]

        main_topics = []
        for title in topics_data:
            author = random.choice(profiles)
            topic = Topic.objects.create(
                title=title,
                author=author,
                status='ACTIVE',
                upvotes=1
            )
            VoteRecord.objects.create(user=author, topic=topic)
            main_topics.append(topic)

        self.stdout.write("3. 正在為話題添加子論據和點讚...")
        all_topics = main_topics.copy() # 用於後面隨機點讚

        for main_topic in main_topics:
            # 獲取主話題的簡短標題，用於嵌入到論據中
            short_title = main_topic.title[:15] + ("..." if len(main_topic.title) > 15 else "")
            
            # ✅ 動態生成帶有主語的原子化論據
            reasons_support = [
                f"數據顯示「{short_title}」確實如此。",
                f"「{short_title}」符合歷史發展的規律。",
                f"目前的技術趨勢已經證明了「{short_title}」。",
                f"我完全同意「{short_title}」，類似情況身邊已經發生了。"
            ]
            reasons_oppose = [
                f"「{short_title}」純粹是販賣焦慮。",
                f"「{short_title}」邏輯上說不通，因為實際需求也在增加。",
                f"「{short_title}」忽視了人類的主觀能動性。",
                f"「{short_title}」這句話的定義過於模糊。"
            ]

            # 為每個主話題生成 2-5 個論據
            num_args = random.randint(2, 5)
            for _ in range(num_args):
                is_support = random.choice([True, False])
                author = random.choice(profiles)
                content = random.choice(reasons_support) if is_support else random.choice(reasons_oppose)
                
                # 創建論據
                arg_topic = Topic.objects.create(
                    title=content, # 現在標題本身已經包含了主語，不再需要額外後綴
                    author=author,
                    status='ARGUMENT',
                    upvotes=1
                )
                VoteRecord.objects.create(user=author, topic=arg_topic)
                all_topics.append(arg_topic)
                
                # 建立關聯
                Relation.objects.create(
                    source=arg_topic,
                    target=main_topic,
                    relation_type='SUPPORT' if is_support else 'OPPOSE',
                    created_by=author,
                )

        # 隨機撒讚 (模擬社區熱度)
        self.stdout.write("正在隨機分配點讚...")
        for user in profiles:
            # 每個人隨機點讚 5-15 個話題
            topics_to_vote = random.sample(all_topics, random.randint(5, 15))
            for t in topics_to_vote:
                if t.author != user: # 不給自己點讚
                    if not VoteRecord.objects.filter(user=user, topic=t).exists():
                        t.upvotes += 1
                        t.author.reputation += 0.1
                        t.author.save()
                        t.save()
                        VoteRecord.objects.create(user=user, topic=t)

        self.stdout.write("4. 正在製造爭議並將案件送入法庭...")
        # 挑選一個無辜的論據，人為給它刷 5 個動議
        victim_topic = random.choice([t for t in all_topics if t.status == 'ARGUMENT'])
        attackers = random.sample([p for p in profiles if p.reputation >= 40], 5) # 只有大於40分的能舉報
        
        motion_types = ['fallacy', 'ambiguous', 'inflammatory']
        for attacker in attackers:
            m_type = random.choice(motion_types)
            MotionRecord.objects.create(user=attacker, topic=victim_topic, motion_type=m_type)
            
            if m_type == 'fallacy': victim_topic.motion_fallacy += 1
            elif m_type == 'ambiguous': victim_topic.motion_ambiguous += 1
            elif m_type == 'inflammatory': victim_topic.motion_inflammatory += 1
        
        # 強制凍結並生成法庭案件
        victim_topic.status = 'FROZEN'
        victim_topic.save()
        JuryTrial.objects.create(topic=victim_topic, status='RECRUITING')

        self.stdout.write(self.style.SUCCESS('🎉 數據填充完成！快去首頁看看熱鬧的社區吧！'))