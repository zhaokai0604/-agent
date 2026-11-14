package com.award.log.config;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SystemConfigFileSupportReadForUpdateTest {

    @TempDir
    Path tempDir;

    @Test
    void missingFileIsTreatedAsEmptyConfig() {
        Map<String, Object> root = SystemConfigFileSupport.readJsonFileForUpdate(tempDir.resolve("absent.json"));

        assertTrue(root.isEmpty());
    }

    @Test
    void validFileIsRead() throws Exception {
        Path file = tempDir.resolve("override.json");
        Files.writeString(file, "{\"runtime\":{\"dryRunGlobal\":true}}");

        Map<String, Object> root = SystemConfigFileSupport.readJsonFileForUpdate(file);

        assertFalse(root.isEmpty());
        assertTrue(root.containsKey("runtime"));
    }

    @Test
    void corruptFileThrowsAndIsLeftUntouched() throws Exception {
        Path file = tempDir.resolve("override.json");
        Files.writeString(file, "{not json");

        assertThrows(IllegalStateException.class, () -> SystemConfigFileSupport.readJsonFileForUpdate(file));
        assertEquals("{not json", Files.readString(file));
    }

    @Test
    void lenientReadStillReturnsEmptyForCorruptFile() throws Exception {
        Path file = tempDir.resolve("override.json");
        Files.writeString(file, "{not json");

        assertTrue(SystemConfigFileSupport.readJsonFile(file).isEmpty());
    }
}
