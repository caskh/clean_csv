#include "third_party/csv-parser/csv.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_set>
#include <vector>

namespace {

constexpr std::array<std::string_view, 8> order_headers = {
    "Дата", "Клиент", "Город", "Сумма", "Кол-во", "Статус", "Менеджер", "Комментарий"
};

constexpr std::string_view ascii_whitespace = " \t\r\n\v\f";
constexpr std::string_view nb_space = "\xc2\xa0";
constexpr std::string_view narrow_nb_space = "\xe2\x80\xaf";

std::size_t space_width(std::string_view value) {
    if (!value.empty() && ascii_whitespace.find(value.front()) != std::string_view::npos) {
        return 1;
    }
    if (value.starts_with(nb_space)) {
        return nb_space.size();
    }
    return value.starts_with(narrow_nb_space) ? narrow_nb_space.size() : 0;
}

std::string_view trim(std::string_view value) {
    while (const auto width = space_width(value)) {
        value.remove_prefix(width);
    }
    while (!value.empty()) {
        if (ascii_whitespace.find(value.back()) != std::string_view::npos) {
            value.remove_suffix(1);
        } else if (value.ends_with(nb_space)) {
            value.remove_suffix(nb_space.size());
        } else if (value.ends_with(narrow_nb_space)) {
            value.remove_suffix(narrow_nb_space.size());
        } else {
            break;
        }
    }
    return value;
}

bool is_orders_csv(const std::vector<std::string>& headers) {
    return headers.size() >= order_headers.size() &&
        std::ranges::equal(std::ranges::subrange(headers.begin(), headers.begin() + order_headers.size()),
                           order_headers, {}, trim);
}

char order_separator(std::string_view header) {
    if (header.starts_with("\xef\xbb\xbf")) header.remove_prefix(3);
    const auto separator = header.find_first_of(";,");
    if (separator == std::string_view::npos) return '\0';
    const auto first = trim(header.substr(0, separator));
    if ((first == "Дата" || first == "\"Дата\"") && header.find("Комментарий") != std::string_view::npos) {
        return header[separator];
    }
    return '\0';
}

void remove_quote_padding(std::string& input, char separator) {
    // Fix horizontal padding outside a quoted field without changing its contents or escaped quotes.
    std::size_t write = input.starts_with("\xef\xbb\xbf") ? 3 : 0;
    bool field_start = true;
    bool quoted = false;
    for (std::size_t read = write; read < input.size(); ++read) {
        const char ch = input[read];
        if (!quoted && field_start && (ch == ' ' || ch == '\t')) {
            const auto next = input.find_first_not_of(" \t", read + 1);
            if (next != std::string::npos && input[next] == '"') {
                read = next - 1;
                continue;
            }
            field_start = false;
        }
        input[write++] = ch;
        if (quoted) {
            if (ch != '"') continue;
            if (read + 1 < input.size() && input[read + 1] == '"') {
                input[write++] = input[++read];
                continue;
            }
            const auto next = input.find_first_not_of(" \t", read + 1);
            if (next == std::string::npos) {
                read = input.size() - 1;
            } else if (input[next] == separator || input[next] == '\r' || input[next] == '\n') {
                read = next - 1;
            } else {
                throw std::runtime_error("Unexpected text after a closing quote in the orders CSV");
            }
            quoted = false;
        } else if (ch == separator || ch == '\r' || ch == '\n') {
            field_start = true;
        } else if (field_start && ch == '"') {
            quoted = true;
            field_start = false;
        } else if (ch != ' ' && ch != '\t') {
            field_start = false;
        }
    }
    if (quoted) throw std::runtime_error("Unterminated quoted field in the orders CSV");
    input.resize(write);
}

std::string category_key(std::string_view value) {
    constexpr std::array<std::string_view, 5> quotes = {"«", "»", "“", "”", "\""};
    std::string key;
    key.reserve(value.size());
    bool space = false;
    while (!value.empty()) {
        const auto quote = std::ranges::find_if(quotes, [value](auto q) { return value.starts_with(q); });
        if (quote != quotes.end()) {
            value.remove_prefix(quote->size());
            continue;
        }

        auto width = space_width(value);
        if (value.front() == ',') width = 1;
        if (value.starts_with("\xc2\xad")) width = 2;
        if (width) {
            space = !key.empty();
            value.remove_prefix(width);
            continue;
        }

        if (space) key.push_back(' ');
        space = false;
        const auto first = static_cast<unsigned char>(value.front());
        if (first == 0xd0 && value.size() >= 2) {
            const auto second = static_cast<unsigned char>(value[1]);
            if (second == 0x81) {
                key.append("ё");
                value.remove_prefix(2);
                continue;
            }
            if (second >= 0x90 && second <= 0xaf) {
                key.push_back(static_cast<char>(second < 0xa0 ? 0xd0 : 0xd1));
                key.push_back(static_cast<char>(second < 0xa0 ? second + 0x20 : second - 0x20));
                value.remove_prefix(2);
                continue;
            }
        }
        key.push_back(static_cast<char>(first >= 'A' && first <= 'Z' ? first + ('a' - 'A') : first));
        value.remove_prefix(1);
    }
    return key;
}

using Category = std::pair<std::string_view, std::string_view>;
constexpr Category clients[] = {
    {"ооо ромашка", "ООО Ромашка"}, {"ооо кварц", "ООО Кварц"}, {"ао гранит", "АО «Гранит»"},
    {"ип смирнова", "ИП Смирнова"}, {"ао орион", "АО «Орион»"}, {"ооо сигма", "ООО «Сигма»"},
    {"ао вектор", "АО Вектор"}, {"ооо альфа трейд", "ООО «Альфа Трейд»"},
    {"ооо меркурий", "ООО «Меркурий»"}, {"ип петров", "ИП Петров"}, {"ип кузнецов", "ИП Кузнецов"},
    {"ооо дельта", "ООО Дельта"}, {"ооо альфа-трейд", "ООО «Альфа Трейд»"},
    {"ао грнаит", "АО «Гранит»"}, {"оо сигма", "ООО «Сигма»"}
};
constexpr Category cities[] = {
    {"казань", "Казань"}, {"москва", "Москва"}, {"уфа", "Уфа"}, {"новосибирск", "Новосибирск"},
    {"санкт-петербург", "Санкт-Петербург"}, {"екатеринбург", "Екатеринбург"},
    {"краснодар", "Краснодар"}, {"пермь", "Пермь"}, {"нижний новгород", "Нижний Новгород"},
    {"самара", "Самара"}, {"казнь", "Казань"}, {"казаньь", "Казань"}, {"екатеринбур", "Екатеринбург"},
    {"санкт петербург", "Санкт-Петербург"}, {"санкт-пеtербург", "Санкт-Петербург"}
};
constexpr Category statuses[] = {
    {"оплачен", "Оплачен"}, {"отгружен", "Отгружен"}, {"новый", "Новый"}, {"отменён", "Отменён"},
    {"возврат", "Возврат"}, {"в обработке", "В обработке"}, {"оплчен", "Оплачен"}, {"отменен", "Отменён"}
};
constexpr Category managers[] = {
    {"кузнецова е.", "Кузнецова Е."}, {"морозов д.", "Морозов Д."}, {"сидоров к.", "Сидоров К."},
    {"иванов а.", "Иванов А."}, {"петрова м.", "Петрова М."}
};
constexpr Category comments[] = {
    {"доставка в пятницу", "доставка в пятницу"}, {"срочно", "срочно"}, {"уточнить адрес", "уточнить адрес"},
    {"счёт потерян", "счёт потерян"}, {"самовывоз", "самовывоз"},
    {"оплата по счёту", "оплата по счёту"}, {"нужна отсрочка", "нужна отсрочка"}
};

template<std::size_t Size>
std::string_view normalize_category(std::string_view value, const Category (&lookup)[Size]) {
    if (value.empty()) return {};
    constexpr std::string_view missing[] = {
        "", "-", "–", "—", "n/a", "null", "none", "нет данных", "не указано", "не указана", "не указан"
    };
    const auto key = category_key(value);
    if (std::ranges::find(missing, key) != std::end(missing)) return {};
    const auto match = std::ranges::find(lookup, key, &Category::first);
    return match == std::end(lookup) ? value : match->second;
}

bool digits(std::string_view value) {
    return !value.empty() && value.find_first_not_of("0123456789") == std::string_view::npos;
}

unsigned number(std::string_view value) {
    if (value.empty()) return 0;
    unsigned result = 0;
    const auto end = value.data() + value.size();
    const auto parsed = std::from_chars(value.data(), end, result);
    return parsed.ec == std::errc{} && parsed.ptr == end ? result : 0;
}

std::string normalize_date(std::string_view value) {
    std::string named;
    std::string_view year, month, day;
    unsigned month_number = 0;
    const bool iso = value.size() == 10 && value[4] == '-' && value[7] == '-';
    if (iso) {
        year = value.substr(0, 4);
        month = value.substr(5, 2);
        day = value.substr(8, 2);
    } else if (value.size() == 8 && digits(value)) {
        day = value.substr(0, 2);
        month = value.substr(2, 2);
        year = value.substr(4);
    } else {
        const char separator = value.find('/') != std::string_view::npos ? '/' : '.';
        auto first = value.find(separator);
        if (first == std::string_view::npos) {
            named = category_key(value);
            value = named;
            first = value.find(' ');
            if (first == std::string_view::npos) return {};
            const auto second = value.find(' ', first + 1);
            if (second == std::string_view::npos) return {};
            constexpr std::string_view months[] = {
                "января", "февраля", "марта", "апреля", "мая", "июня",
                "июля", "августа", "сентября", "октября", "ноября", "декабря"
            };
            const auto found = std::ranges::find(months, value.substr(first + 1, second - first - 1));
            if (found == std::end(months)) return {};
            month_number = static_cast<unsigned>(found - std::begin(months)) + 1;
            day = value.substr(0, first);
            year = value.substr(second + 1);
        } else {
            const auto second = value.find(separator, first + 1);
            if (second == std::string_view::npos) return {};
            day = value.substr(0, first);
            month = value.substr(first + 1, second - first - 1);
            year = value.substr(second + 1);
            // Slash dates prefer DMY unless the second component can only be a day.
            if (separator == '/' && number(day) <= 12 && number(month) > 12) std::swap(day, month);
        }
    }

    if (day.size() > 2 || (month_number == 0 && (!digits(month) || month.size() > 2)) ||
        (year.size() != 2 && year.size() != 4) || !digits(year)) {
        return {};
    }
    auto y = number(year);
    if (year.size() == 2) y += y <= 68 ? 2000 : 1900;
    const auto m = month_number == 0 ? number(month) : month_number;
    const auto d = number(day);
    const std::chrono::year_month_day date = std::chrono::year(static_cast<int>(y)) /
        std::chrono::month(m) / std::chrono::day(d);
    if (y == 0 || !date.ok()) return {};
    if (iso) return std::string(value);

    return std::to_string(10000 + y).substr(1) + '-' + std::to_string(100 + m).substr(1) +
        '-' + std::to_string(100 + d).substr(1);
}

std::string normalize_number(std::string_view value, bool quantity = false) {
    for (const std::string_view suffix : {quantity ? "шт." : "руб.", quantity ? "шт" : "руб", quantity ? "шт" : "₽"}) {
        if (value.ends_with(suffix)) {
            value = trim(value.substr(0, value.size() - suffix.size()));
            break;
        }
    }
    const bool negative = value.starts_with('-');
    if (negative || value.starts_with('+')) value.remove_prefix(1);
    const auto separator = value.find_first_of(".,");
    auto integer = value.substr(0, separator);
    const auto fraction = separator == std::string_view::npos ? "" : value.substr(separator + 1);
    if (separator != std::string_view::npos && (!digits(fraction) || fraction.size() > 2)) return {};

    std::string whole;
    auto group_start = integer;
    while (!integer.empty()) {
        if (const auto width = space_width(integer); width > 1 || integer.front() == ' ') {
            const auto length = group_start.size() - integer.size();
            if ((whole.empty() && (length < 1 || length > 3)) || (!whole.empty() && length != 3)) return {};
            const auto group = group_start.substr(0, length);
            if (!digits(group)) return {};
            whole.append(group);
            integer.remove_prefix(width);
            group_start = integer;
        } else {
            integer.remove_prefix(1);
        }
    }
    if (!digits(group_start) || (!whole.empty() && group_start.size() != 3)) return {};
    whole.append(group_start);
    const auto first_nonzero = whole.find_first_not_of('0');
    whole = first_nonzero == std::string::npos ? "0" : whole.substr(first_nonzero);
    const auto fractional_nonzero = fraction.find_first_not_of('0') != std::string_view::npos;
    if (quantity) {
        return negative || fractional_nonzero ? "" : whole;
    }
    if (negative && (whole != "0" || fractional_nonzero)) whole.insert(0, 1, '-');
    whole.append(".").append(fraction).append(2 - fraction.size(), '0');
    return whole;
}

template<char Delimiter>
void write_clean_rows(std::ostream& output, csv::CSVReader& reader, bool drop_incomplete, bool verbose) {
    const auto& headers = reader.get_col_names();
    const bool orders = is_orders_csv(headers);
    const auto width = orders ? order_headers.size() : headers.size();
    if (orders && std::any_of(headers.begin() + width, headers.end(), [](auto& name) { return !trim(name).empty(); })) {
        throw std::runtime_error("Additional order columns must be unnamed and empty");
    }
    csv::DelimWriter<std::ostream, Delimiter, '"'> writer(output, !orders);
    writer.set_auto_flush(false);

    std::vector<std::string_view> fields;
    fields.reserve(width);
    for (std::size_t i = 0; i < width; ++i) {
        fields.push_back(trim(headers[i]));
    }
    writer << fields;

    std::unordered_set<std::string> seen;
    std::string row_key;
    std::size_t written = 0;
    std::size_t skipped = 0;
    for (const auto& row : reader) {
        for (std::size_t i = width; i < row.size(); ++i) {
            if (!orders || !trim(row[i].get_sv()).empty()) {
                throw std::runtime_error("Unexpected extra field in CSV record " + std::to_string(written + skipped + 2));
            }
        }

        fields.clear();
        for (std::size_t i = 0; i < std::min(width, row.size()); ++i) {
            fields.push_back(trim(row[i].get_sv()));
        }
        fields.resize(width);
        if (std::ranges::all_of(fields, &std::string_view::empty)) {
            ++skipped;
            continue;
        }

        std::string date, amount, quantity;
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
            amount = normalize_number(fields[3]);
            quantity = normalize_number(fields[4], true);
            fields[0] = date;
            fields[1] = normalize_category(fields[1], clients);
            fields[2] = normalize_category(fields[2], cities);
            fields[3] = amount;
            fields[4] = quantity;
            fields[5] = normalize_category(fields[5], statuses);
            fields[6] = normalize_category(fields[6], managers);
            fields[7] = normalize_category(fields[7], comments);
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
        format.delimiter(std::vector<char>{',', ';'}).header_row(0).trim({' ', '\t'})
            .variable_columns(csv::VariableColumnPolicy::KEEP);
        std::error_code size_error;
        const auto size = std::filesystem::file_size(input_path, size_error);
        const bool small_file = !size_error && size <= 1024 * 1024;
        if (small_file) {
            format.threading(false);
        }
        std::ifstream input(input_path, std::ios::binary);
        if (!input) {
            throw std::runtime_error("Could not open the input CSV");
        }
        std::string first_line;
        std::getline(input, first_line);
        const char order_delimiter = order_separator(first_line);
        input.clear();
        input.seekg(0);

        std::string repaired;
        auto reader = [&]() {
            if (order_delimiter != '\0') {
                repaired.assign(std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>());
                remove_quote_padding(repaired, order_delimiter);
                format.delimiter(order_delimiter);
                return csv::parse_unsafe(repaired, format);
            }
#ifdef _WIN32
            // The reader's filename overload uses a narrow path. A stream accepts native wide paths.
            return csv::CSVReader(input, format);
#else
            return csv::CSVReader(input_path.native(), format);
#endif
        }();
        if (reader.get_col_names().empty()) {
            throw std::runtime_error("Input CSV has no header");
        }

        const auto write_result = [&](std::ostream& output) {
            if (is_orders_csv(reader.get_col_names()) || reader.get_format().get_delim() == ';') {
                write_clean_rows<';'>(output, reader, drop_incomplete, verbose);
            } else {
                write_clean_rows<','>(output, reader, drop_incomplete, verbose);
            }
        };
        std::ostringstream buffered;
        if (small_file) {
            write_result(buffered);
        }

        std::ofstream output(output_path, std::ios::binary);
        if (!output) {
            throw std::runtime_error("Could not open the output CSV");
        }

        if (small_file) {
            output << buffered.view();
        } else {
            write_result(output);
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
