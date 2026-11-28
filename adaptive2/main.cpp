#include "third_party/csv-parser/csv.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_set>
#include <vector>

namespace {

std::string_view trim(std::string_view value) {
    constexpr std::string_view whitespace = " \t\r\n";
    const auto first = value.find_first_not_of(whitespace);
    if (first == std::string_view::npos) {
        return {};
    }
    return value.substr(first, value.find_last_not_of(whitespace) - first + 1);
}

bool is_orders_csv(const std::vector<std::string>& headers) {
    constexpr std::array<std::string_view, 8> order_headers = {
        "Дата", "Клиент", "Город", "Сумма", "Кол-во", "Статус", "Менеджер", "Комментарий"
    };
    return std::ranges::equal(headers, order_headers, {}, trim);
}

std::string normalize_date(std::string_view value) {
    if (value.size() != 10) {
        return {};
    }

    std::string_view year, month, day;
    if (value[4] == '-' && value[7] == '-') {
        year = value.substr(0, 4);
        month = value.substr(5, 2);
        day = value.substr(8, 2);
    } else if ((value[2] == '.' || value[2] == '/') && value[2] == value[5]) {
        day = value.substr(0, 2);
        month = value.substr(3, 2);
        year = value.substr(6, 4);
    } else {
        return {};
    }

    const auto number = [](std::string_view digits) {
        unsigned result = 0;
        const auto end = digits.data() + digits.size();
        const auto parsed = std::from_chars(digits.data(), end, result);
        return parsed.ec == std::errc{} && parsed.ptr == end ? result : 0;
    };
    const auto y = number(year);
    const std::chrono::year_month_day date = std::chrono::year(static_cast<int>(y)) /
        std::chrono::month(number(month)) / std::chrono::day(number(day));
    if (y == 0 || !date.ok()) {
        return {};
    }

    std::string result;
    result.append(year).append("-").append(month).append("-").append(day);
    return result;
}

std::string normalize_amount(std::string_view value) {
    const auto separator = value.find_first_of(".,");
    const auto whole = value.substr(0, separator);
    const auto fraction = separator == std::string_view::npos ? "00" : value.substr(separator + 1);
    const auto digits = [](std::string_view part) {
        return !part.empty() && part.find_first_not_of("0123456789") == std::string_view::npos;
    };
    if (!digits(whole) || !digits(fraction) || fraction.size() > 2) {
        return {};
    }

    const auto first_nonzero = whole.find_first_not_of('0');
    std::string result(first_nonzero == std::string_view::npos ? "0" : whole.substr(first_nonzero));
    result.append(".").append(fraction);
    if (fraction.size() == 1) {
        result.push_back('0');
    }
    return result;
}

template<char Delimiter>
void write_clean_rows(std::ostream& output, csv::CSVReader& reader, bool drop_incomplete, bool verbose) {
    const auto& headers = reader.get_col_names();
    const bool orders = is_orders_csv(headers);
    csv::DelimWriter<std::ostream, Delimiter, '"'> writer(output);
    writer.set_auto_flush(false);

    std::vector<std::string_view> fields;
    fields.reserve(headers.size());
    for (const auto& header : headers) {
        fields.push_back(trim(header));
    }
    writer << fields;

    std::unordered_set<std::string> seen;
    std::string row_key;
    std::size_t written = 0;
    std::size_t skipped = 0;
    for (const auto& row : reader) {
        if (row.size() > headers.size()) {
            throw std::runtime_error("Too many fields in CSV record " + std::to_string(written + skipped + 2));
        }

        fields.clear();
        for (std::size_t i = 0; i < row.size(); ++i) {
            fields.push_back(trim(row[i].get_sv()));
        }
        fields.resize(headers.size());
        if (std::ranges::all_of(fields, &std::string_view::empty)) {
            ++skipped;
            continue;
        }

        std::string date, amount;
        if (orders) {
            // Compare source records so invalid values that become empty do not merge distinct orders.
            row_key.clear();
            for (auto field : fields) {
                row_key.append(std::to_string(field.size())).append(":").append(field);
            }
            if (!seen.insert(row_key).second) {
                ++skipped;
                continue;
            }

            date = normalize_date(fields[0]);
            amount = normalize_amount(fields[3]);
            fields[0] = date;
            fields[3] = amount;
            if (fields[5] == "ОПЛАЧЕН" || fields[5] == "Оплчен") {
                fields[5] = "Оплачен";
            }
        }

        if (drop_incomplete && std::ranges::any_of(fields, &std::string_view::empty)) {
            ++skipped;
            continue;
        }
        writer << fields;
        ++written;
    }

    writer.flush();
    if (verbose) {
        std::cerr << "Wrote " << written << " data rows and skipped " << skipped << ".\n";
    }
}

template<class PathChar>
int clean_file(const PathChar* input_name, const PathChar* output_name, bool drop_incomplete, bool verbose) {
    try {
        const std::filesystem::path input_path(input_name);
        const std::filesystem::path output_path(output_name);
        if (std::filesystem::exists(output_path) && std::filesystem::equivalent(input_path, output_path)) {
            throw std::runtime_error("Input and output must be different files");
        }

        csv::CSVFormat format;
        format.delimiter(std::vector<char>{',', ';'}).header_row(0).variable_columns(csv::VariableColumnPolicy::KEEP);
        std::error_code size_error;
        const auto size = std::filesystem::file_size(input_path, size_error);
        if (!size_error && size <= 1024 * 1024) {
            format.threading(false);
        }
#ifdef _WIN32
        // The reader's filename overload uses a narrow path. A stream accepts native wide paths.
        std::ifstream input(input_path, std::ios::binary);
        if (!input) {
            throw std::runtime_error("Could not open the input CSV");
        }
        csv::CSVReader reader(input, format);
#else
        csv::CSVReader reader(input_path.native(), format);
#endif
        if (reader.get_col_names().empty()) {
            throw std::runtime_error("Input CSV has no header");
        }

        std::ofstream output(output_path, std::ios::binary);
        if (!output) {
            throw std::runtime_error("Could not open the output CSV");
        }

        if (reader.get_format().get_delim() == ';') {
            write_clean_rows<';'>(output, reader, drop_incomplete, verbose);
        } else {
            write_clean_rows<','>(output, reader, drop_incomplete, verbose);
        }

        output.close();
        if (!output) {
            throw std::runtime_error("Could not finish writing the output CSV");
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "clean_csv: " << error.what() << '\n';
        return 1;
    }
}

} // namespace

#ifdef CLEAN_CSV_SHARED
#ifdef _WIN32
#define CLEAN_CSV_EXPORT __declspec(dllexport)
#else
#define CLEAN_CSV_EXPORT __attribute__((visibility("default")))
#endif

extern "C" CLEAN_CSV_EXPORT int clean_csv_file(
    const std::filesystem::path::value_type* input,
    const std::filesystem::path::value_type* output,
    int drop_incomplete
) {
    return clean_file(input, output, drop_incomplete != 0, false);
}
#else
int main(int argc, char* argv[]) {
    const bool drop_incomplete = argc == 4 && std::string_view(argv[3]) == "--drop-incomplete";
    if (argc != 3 && !drop_incomplete) {
        std::cerr << "Usage: clean_csv INPUT.csv OUTPUT.csv [--drop-incomplete]\n";
        return 2;
    }
    return clean_file(argv[1], argv[2], drop_incomplete, true);
}
#endif
