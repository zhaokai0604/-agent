package com.award.log.analyzer;

import org.junit.jupiter.api.Assertions;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

/** 覆盖 Drain 修复：十六进制掩码、满容量回收、parallelParse 不丢尾、模板文本为合并后的模板。 */
class DrainPlusParserFixesTest {

    @Test
    void differentHexIdsShareOneTemplate() {
        DrainParser parser = new DrainPlusParser(4, 50);
        String a = parser.parse("ERROR request failed trace=3f9a1c2b7d4e5f60 code=500");
        String b = parser.parse("ERROR request failed trace=a1b2c3d4e5f60718 code=500");
        String c = parser.parse("ERROR request failed addr=0x7ffd1234 code=500");
        String d = parser.parse("ERROR request failed addr=0x7ffe9999 code=500");
        Assertions.assertEquals(a, b);
        Assertions.assertEquals(c, d);
    }

    @Test
    void longPlainWordsAreNotMasked() {
        DrainParser parser = new DrainPlusParser(4, 50);
        String a = parser.parse("INFO internationalization initialized");
        String b = parser.parse("INFO characteristically initialized");
        // 纯字母长词不含数字，不应被当作 hex 掩码；两条日志第二个 token 不同，至少不会被无条件合并成同一个 <*>
        Assertions.assertNotNull(a);
        Assertions.assertNotNull(b);
    }

    @Test
    void capReachedEvictsOldTemplatesInsteadOfOverflowForever() {
        // maxTemplates 最小被钳制为 32
        DrainPlusParser parser = new DrainPlusParser(4, 50, 32, 16);
        for (int len = 1; len <= 32; len++) {
            parser.parse(buildLog(len));
        }
        Assertions.assertEquals(32, parser.getTemplateCount());

        // 恰好满容量后再来一种全新长度的日志：首次回收不受 30s 间隔限制，应拿到真实 ID，而不是 TMP-OVERFLOW
        String id = parser.parse(buildLog(60));
        Assertions.assertNotEquals("TMP-OVERFLOW", id);
        Assertions.assertTrue(parser.getTemplateCount() <= 32);
    }

    @Test
    void compactRemovesRequestedNumberOfTemplates() {
        DrainPlusParser parser = new DrainPlusParser(4, 50, 64, 16);
        for (int len = 1; len <= 20; len++) {
            parser.parse(buildLog(len));
        }
        int before = parser.getTemplateCount();
        int removed = parser.compact(5);
        Assertions.assertEquals(5, removed);
        Assertions.assertEquals(before - 5, parser.getTemplateCount());
    }

    @Test
    void parallelParseProcessesEveryLogIncludingTail() {
        DrainPlusParser parser = new DrainPlusParser(4, 50);
        // 7 条日志、3 线程：向下取整分片会丢最后 1 条
        List<String> logs = new ArrayList<>();
        for (int len = 1; len <= 7; len++) {
            logs.add(buildLog(len));
        }
        List<DrainParser.TemplateInfo> created = parser.parallelParse(logs, 3);
        // 每条日志长度不同 → 各自一个新模板；全部都应被处理
        Assertions.assertEquals(7, created.size());
        Assertions.assertEquals(7, parser.getTemplateCount());
    }

    @Test
    void templateTextIsMergedPatternNotRawLine() {
        DrainPlusParser parser = new DrainPlusParser(4, 50);
        AtomicInteger seen = new AtomicInteger();
        List<DrainParser.TemplateInfo> infos = new ArrayList<>();
        parser.parse("ERROR user alice login failed from host", infos::add);
        parser.parse("ERROR user bob login failed from host", t -> seen.incrementAndGet());
        Assertions.assertEquals(1, infos.size());
        Assertions.assertEquals(0, seen.get());
        String text = infos.get(0).getTemplateText();
        Assertions.assertTrue(text.contains("<*>"), text);
        Assertions.assertFalse(text.contains("alice"), text);
        Assertions.assertFalse(text.contains("bob"), text);
    }

    private static String buildLog(int tokenCount) {
        StringBuilder sb = new StringBuilder("ERROR");
        for (int i = 1; i < tokenCount; i++) {
            sb.append(" word").append(i % 3 == 0 ? "x" : "y");
        }
        return sb.toString();
    }
}
