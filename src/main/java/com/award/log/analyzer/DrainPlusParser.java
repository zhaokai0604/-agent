package com.award.log.analyzer;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.Consumer;
import java.util.regex.Pattern;

/**
 * Drain 在线日志解析的工程化实现（标准 Drain 流程 + 容量保护，没有改动 Drain 的聚类算法本身）：
 * <ol>
 *   <li>对原始日志做变量掩码（UUID、IPv4、浮点、整数等）→ 令牌序列</li>
 *   <li>按<strong>令牌个数</strong>分桶（长度树第一层，减少误合并）</li>
 *   <li>以前缀深度 {@code maxDepth} 在 Trie 上导航（掩码后的 token 作边键）</li>
 *   <li>在叶节点簇（cluster list）内按<strong>序列相似度</strong>寻找最佳模板；
 *       达到阈值则<strong>合并</strong>：不一致位置泛化为 {@link #PARAM_TOKEN}</li>
 *   <li>无匹配则新建簇并分配单调模板 ID</li>
 * </ol>
 * <p>
 * 线程安全：按令牌长度分桶后仅在桶内加锁，并行分片解析时不同长度桶可并发写入。
 * <p>
 * <b>内存上限（防 OOM）：</b>本 Bean 是全局单例，批量分析 / 实时流 / MCP 共用同一棵树。
 * 高基数日志会不断新建簇和 trie 子节点，因此引入：
 * <ul>
 *   <li>{@code maxTemplates}：全局模板数硬上限，到顶后只并入最近簇、不再 new</li>
 *   <li>{@code maxChildren}：单节点子边上限，过多时走 {@link #PARAM_TOKEN} 边，避免前缀爆炸</li>
 *   <li>到达 {@code maxTemplates} 后不再永久溢出：按最久未命中（LRU）回收一部分模板，见 {@link #compact(int)}；
 *       回收后同类日志再次出现会得到新的模板 ID</li>
 * </ul>
 * <p>
 * 前缀深度 {@code maxDepth} 默认 4（Drain 论文取 4，即只看前 2 个 token 导航）。深度越大，
 * 前缀里的非数字变量词（用户名、主机名等）越容易把同一类日志拆成多个模板。
 */
@Component
@Qualifier("drainPlusParser")
public class DrainPlusParser implements DrainParser {

    /** 与 Logpai / 文献一致的参数占位符 */
    public static final String PARAM_TOKEN = "<*>";

    private static final Pattern TOKEN_WHITESPACE = Pattern.compile("\\s+");
    private static final Pattern TOKEN_UUID = Pattern.compile(
            "(?i)[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}");
    private static final Pattern TOKEN_IPV4 = Pattern.compile(
            "(?<!\\d)(?:\\d{1,3}\\.){3}\\d{1,3}(?!\\d)");
    /** 0x 前缀十六进制（地址、句柄）。 */
    private static final Pattern TOKEN_HEX_PREFIXED = Pattern.compile("(?i)\\b0x[0-9a-f]+\\b");
    /** 16 位及以上的纯十六进制串（trace id、哈希、容器 id 等）；要求至少含一个数字，避免误伤长英文单词。 */
    private static final Pattern TOKEN_LONG_HEX = Pattern.compile("(?i)(?<![\\w])(?=[0-9a-f]*\\d)[0-9a-f]{16,}(?![\\w])");
    private static final Pattern TOKEN_FLOAT = Pattern.compile("\\d+\\.\\d+");
    private static final Pattern TOKEN_INT = Pattern.compile("\\d+");

    private final int maxDepth;
    /**
     * 相似度阈值（百分比 1–100）：相似度 = 匹配令牌数 / max(模板长, 日志长)，
     * 其中模板侧 {@link #PARAM_TOKEN} 与任意令牌视为匹配。
     */
    private final int similarityThresholdPercent;
    /** 全局模板（簇）数量硬上限，配置项 log.analyzer.drain.max-templates */
    private final int maxTemplates;
    /** Trie 单节点最大子边数，配置项 log.analyzer.drain.max-children */
    private final int maxChildren;

    private final Map<Integer, LengthBucket> lengthBuckets = new ConcurrentHashMap<>();
    private final AtomicLong templateCounter = new AtomicLong(1);
    /** 当前存活模板数，与 maxTemplates 比较；达到上限后禁止新建簇 */
    private final AtomicLong liveTemplateCount = new AtomicLong(0);
    /** 两次回收之间的最短间隔，避免高基数日志下每条日志都触发全树扫描。 */
    private static final long COMPACT_MIN_INTERVAL_MS = 30_000L;
    private final AtomicBoolean compacting = new AtomicBoolean(false);
    private volatile long lastCompactAtMs = 0L;

    /** 测试/手工构造：使用默认上限 8000 / 256。 */
    public DrainPlusParser(int maxDepth, int similarityThresholdPercent) {
        this(maxDepth, similarityThresholdPercent, 8_000, 256);
    }

    @Autowired
    public DrainPlusParser(
            @Value("${log.analyzer.drain.max-depth:4}") int maxDepth,
            @Value("${log.analyzer.drain.sim-threshold:50}") int similarityThresholdPercent,
            @Value("${log.analyzer.drain.max-templates:8000}") int maxTemplates,
            @Value("${log.analyzer.drain.max-children:256}") int maxChildren) {
        this.maxDepth = Math.max(1, Math.min(32, maxDepth));
        this.similarityThresholdPercent = clamp(similarityThresholdPercent, 1, 100);
        this.maxTemplates = Math.max(32, maxTemplates);
        this.maxChildren = Math.max(8, maxChildren);
    }

    private static int clamp(int v, int lo, int hi) {
        return Math.max(lo, Math.min(hi, v));
    }

    @Override
    public String parse(String raw) {
        return parse(raw, null);
    }

    @Override
    public String parse(String raw, Consumer<TemplateInfo> onNewTemplate) {
        if (raw == null || raw.isBlank()) {
            return "EMPTY";
        }
        String[] tokens = preprocessAndTokenize(raw);
        if (tokens.length == 1 && "EMPTY".equals(tokens[0])) {
            return "EMPTY";
        }
        int len = tokens.length;
        if (liveTemplateCount.get() >= maxTemplates) {
            // 必须在持有任何桶锁之前调用：compact 会逐个获取桶锁，调用方持锁会有死锁风险
            maybeCompact();
        }
        LengthBucket bucket = lengthBuckets.computeIfAbsent(len, k -> new LengthBucket());
        synchronized (bucket) {
            TrieNode leaf = bucket.walkOrCreateLeaf(tokens, maxDepth, maxChildren);
            return leaf.matchOrCreateCluster(
                    tokens, onNewTemplate, templateCounter, liveTemplateCount,
                    similarityThresholdPercent, maxTemplates, len);
        }
    }

    @Override
    public List<TemplateInfo> parallelParse(List<String> rawLogs, int threads) {
        if (rawLogs == null || rawLogs.isEmpty()) {
            return Collections.emptyList();
        }
        List<TemplateInfo> results = Collections.synchronizedList(new ArrayList<>());
        int nThreads = Math.max(1, threads);
        // 向上取整：用向下取整会把 size % nThreads 条尾部日志丢掉
        int partitionSize = Math.max(1, (rawLogs.size() + nThreads - 1) / nThreads);

        Thread[] threadList = new Thread[nThreads];
        for (int t = 0; t < nThreads; t++) {
            int start = t * partitionSize;
            int end = Math.min(start + partitionSize, rawLogs.size());
            if (start >= rawLogs.size()) {
                break;
            }
            threadList[t] = new Thread(() -> {
                for (int i = start; i < end; i++) {
                    parse(rawLogs.get(i), results::add);
                }
            }, "drain-plus-worker-" + t);
            threadList[t].start();
        }

        for (Thread thread : threadList) {
            if (thread != null) {
                try {
                    thread.join();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
        }
        return results;
    }

    private void maybeCompact() {
        long now = System.currentTimeMillis();
        if (now - lastCompactAtMs < COMPACT_MIN_INTERVAL_MS) {
            return;
        }
        if (!compacting.compareAndSet(false, true)) {
            return;
        }
        try {
            lastCompactAtMs = now;
            compact(Math.max(1, maxTemplates / 10));
        } finally {
            compacting.set(false);
        }
    }

    /**
     * 回收最久未命中的 {@code target} 个模板（命中数少者优先），返回实际回收数量。
     * 先在各桶锁内各自拍快照、再逐个桶加锁删除，任何时刻只持有一把桶锁。
     * 回收后空的 Trie 节点保留（节点数由 maxChildren 与 maxDepth 约束），只释放簇本身。
     */
    int compact(int target) {
        List<LogCluster> all = new ArrayList<>();
        for (LengthBucket b : lengthBuckets.values()) {
            synchronized (b) {
                b.root.collectClusters(all);
            }
        }
        // 先固化排序键：排序期间其他线程仍在更新 lastSeenMs/hits，直接比较会违反 Comparator 契约
        List<long[]> keys = new ArrayList<>(all.size());
        for (int i = 0; i < all.size(); i++) {
            LogCluster c = all.get(i);
            keys.add(new long[] {c.lastSeenMs, c.hits.get(), i});
        }
        keys.sort(Comparator.<long[]>comparingLong(k -> k[0]).thenComparingLong(k -> k[1]));
        int removed = 0;
        for (long[] k : keys) {
            if (removed >= target) {
                break;
            }
            LogCluster c = all.get((int) k[2]);
            LengthBucket b = lengthBuckets.get(c.tokenCount);
            if (b == null) {
                continue;
            }
            synchronized (b) {
                if (c.owner.clusters.remove(c)) {
                    liveTemplateCount.decrementAndGet();
                    removed++;
                }
            }
        }
        return removed;
    }

    @Override
    public int getTemplateCount() {
        int sum = 0;
        for (LengthBucket b : lengthBuckets.values()) {
            synchronized (b) {
                sum += b.clusterCount();
            }
        }
        return sum;
    }

    @Override
    public Map<String, Object> getStats() {
        Map<String, Object> stats = new LinkedHashMap<>();
        stats.put("version", "plus-canonical");
        stats.put("algorithm", "Drain: length-bucket + prefix trie + cluster similarity + <*> merge");
        stats.put("totalTemplates", getTemplateCount());
        stats.put("maxDepth", maxDepth);
        stats.put("simThreshold", similarityThresholdPercent);
        stats.put("maxTemplates", maxTemplates);
        stats.put("maxChildren", maxChildren);
        stats.put("paramToken", PARAM_TOKEN);
        return stats;
    }

    @Override
    public String getVersion() {
        return "DrainParserPlus";
    }

    // --- 预处理：掩码后分词（顺序：UUID → IPv4 → float → int） ---

    static String[] preprocessAndTokenize(String raw) {
        String s = raw.trim();
        if (s.isEmpty()) {
            return new String[]{"EMPTY"};
        }
        s = TOKEN_UUID.matcher(s).replaceAll(PARAM_TOKEN);
        s = TOKEN_IPV4.matcher(s).replaceAll(PARAM_TOKEN);
        s = TOKEN_HEX_PREFIXED.matcher(s).replaceAll(PARAM_TOKEN);
        s = TOKEN_LONG_HEX.matcher(s).replaceAll(PARAM_TOKEN);
        s = TOKEN_FLOAT.matcher(s).replaceAll(PARAM_TOKEN);
        s = TOKEN_INT.matcher(s).replaceAll(PARAM_TOKEN);
        s = TOKEN_WHITESPACE.matcher(s).replaceAll(" ").trim();
        if (s.isEmpty()) {
            return new String[]{"EMPTY"};
        }
        return s.split(" ");
    }

    /**
     * 序列相似度 ∈ [0,1]。模板中的 {@link #PARAM_TOKEN} 与任意日志令牌计为匹配。
     */
    static double similarity(String[] template, String[] logTokens) {
        int n = Math.max(template.length, logTokens.length);
        if (n == 0) {
            return 1.0;
        }
        int lim = Math.min(template.length, logTokens.length);
        int match = 0;
        for (int i = 0; i < lim; i++) {
            String a = template[i];
            String b = logTokens[i];
            if (a.equals(b)) {
                match++;
            } else if (PARAM_TOKEN.equals(a)) {
                match++;
            }
        }
        return (double) match / n;
    }

    /** 合并模板：逐位置相同保留字面，否则泛化为 {@link #PARAM_TOKEN}；长度取较大者。 */
    static String[] mergeTemplates(String[] template, String[] logTokens) {
        int max = Math.max(template.length, logTokens.length);
        String[] out = new String[max];
        for (int i = 0; i < max; i++) {
            String a = i < template.length ? template[i] : PARAM_TOKEN;
            String b = i < logTokens.length ? logTokens[i] : PARAM_TOKEN;
            if (a.equals(b)) {
                out[i] = a;
            } else if (PARAM_TOKEN.equals(a) || PARAM_TOKEN.equals(b)) {
                out[i] = PARAM_TOKEN;
            } else {
                out[i] = PARAM_TOKEN;
            }
        }
        return out;
    }

    private static final class LengthBucket {
        private final TrieNode root = new TrieNode("<root>");

        LengthBucket() {
        }

        int clusterCount() {
            return root.countClustersRecursive();
        }

        TrieNode walkOrCreateLeaf(String[] tokens, int maxDepth, int maxChildren) {
            TrieNode cur = root;
            // maxDepth includes the length node and terminal cluster level, so a depth of 4
            // uses the first two log tokens as prefix edges (Drain's standard convention).
            int steps = Math.min(Math.max(1, maxDepth - 2), tokens.length);
            for (int i = 0; i < steps; i++) {
                String key = tokens[i];
                TrieNode next = cur.children.get(key);
                if (next == null) {
                    // 子边过多时折叠到 <*>，避免每个独特前缀都占一个节点
                    if (cur.children.size() >= maxChildren) {
                        next = cur.children.computeIfAbsent(PARAM_TOKEN, TrieNode::new);
                    } else {
                        next = cur.children.computeIfAbsent(key, TrieNode::new);
                    }
                }
                cur = next;
            }
            return cur;
        }
    }

    private static final class TrieNode {
        private final String key;
        private final Map<String, TrieNode> children = new ConcurrentHashMap<>();
        private final List<LogCluster> clusters = new ArrayList<>();

        TrieNode(String key) {
            this.key = key;
        }

        void collectClusters(List<LogCluster> out) {
            out.addAll(clusters);
            for (TrieNode c : children.values()) {
                c.collectClusters(out);
            }
        }

        int countClustersRecursive() {
            int n = clusters.size();
            for (TrieNode c : children.values()) {
                n += c.countClustersRecursive();
            }
            return n;
        }

        String matchOrCreateCluster(
                String[] tokens,
                Consumer<TemplateInfo> onNewTemplate,
                AtomicLong templateCounter,
                AtomicLong liveTemplateCount,
                int similarityThresholdPercent,
                int maxTemplates,
                int tokenCount) {
            double threshold = similarityThresholdPercent / 100.0;
            LogCluster best = null;
            double bestSim = -1.0;
            for (LogCluster c : clusters) {
                double sim = similarity(c.templateTokens, tokens);
                if (sim > bestSim) {
                    bestSim = sim;
                    best = c;
                }
            }
            boolean atCap = liveTemplateCount.get() >= maxTemplates;
            // 相似够高，或已达全局上限：一律并入最近簇，禁止树继续长
            if (best != null && (bestSim >= threshold || atCap)) {
                best.templateTokens = mergeTemplates(best.templateTokens, tokens);
                best.lastSeenMs = System.currentTimeMillis();
                best.hits.incrementAndGet();
                return best.templateId;
            }
            // 本叶无簇但全局已满：返回占位 ID，不再分配新模板
            if (atCap) {
                return "TMP-OVERFLOW";
            }

            String newId = "TMP-" + templateCounter.getAndIncrement();
            LogCluster nc = new LogCluster(newId, tokens.clone(), this, tokenCount);
            clusters.add(nc);
            liveTemplateCount.incrementAndGet();
            if (onNewTemplate != null) {
                onNewTemplate.accept(nc);
            }
            return newId;
        }
    }

    private static final class LogCluster implements TemplateInfo {
        private final String templateId;
        private volatile String[] templateTokens;
        private final TrieNode owner;
        private final int tokenCount;
        private volatile long lastSeenMs = System.currentTimeMillis();
        private final AtomicLong hits = new AtomicLong(1);

        LogCluster(String templateId, String[] templateTokens, TrieNode owner, int tokenCount) {
            this.templateId = templateId;
            this.templateTokens = templateTokens;
            this.owner = owner;
            this.tokenCount = tokenCount;
        }

        @Override
        public String getTemplateId() {
            return templateId;
        }

        /** 当前合并后的模板（变量位为 {@code <*>}），不是某一条原始日志。 */
        @Override
        public String getTemplateText() {
            return String.join(" ", templateTokens);
        }

        @Override
        public long getCount() {
            return hits.get();
        }
    }
}
